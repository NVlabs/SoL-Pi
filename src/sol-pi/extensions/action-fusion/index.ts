/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */
/**
 * Action Fusion - fuse a file mutation and its follow-up command into one turn.
 *
 * Base pi rollouts repeatedly showed the same pair of turns: edit or write a
 * file, then run a command to test, build, or start it. This extension replaces
 * the built-in `edit` and `write` tools with versions that take an optional
 * `then_run` object, apply the mutation, run the command, and return one
 * combined observation. The model decision between the two turns disappears.
 *
 * Everything else about `edit` and `write` is inherited from the built-in
 * definitions: their schemas, prompt text, argument shims, and renderers.
 *
 * This standalone version composes only Pi's public tool definitions.
 *
 * Another extension that runs tools somewhere else, such as a sandbox or a
 * remote machine, can hand its operations to the fused tools on the shared
 * event bus (see {@link ACTION_FUSION_OPERATIONS_EVENT}). Without them the
 * fused tools would replace that extension's `edit` and `write` and act on the
 * local machine instead.
 */

import {
	type BashOperations,
	type BashToolOptions,
	createEditToolDefinition,
	type EditOperations,
	createWriteToolDefinition,
	type EditToolDetails,
	type EditToolOptions,
	type ExtensionAPI,
	type ExtensionContext,
	type ExtensionFactory,
	type WriteOperations,
	type WriteToolOptions,
} from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { resolveToolPath } from "./file-queue.ts";
import { isNestedToolCallId, renderSolPiTool, showSolPiSavings } from "../../tui.ts";
import {
	createThenRunSchema,
	type FileReader,
	runFusedMutation,
	type ThenRunInput,
	type ThenRunStatus,
} from "./then-run.ts";

/**
 * Event on `pi.events` that hands the fused tools the operations of an
 * extension that runs tools elsewhere. Emit it while loading; the latest
 * payload applies to every later call. Action Fusion emits
 * {@link ACTION_FUSION_LOADED_EVENT} when it loads, so an extension that
 * loaded earlier can emit its operations again.
 */
export const ACTION_FUSION_OPERATIONS_EVENT = "sol-pi:action-fusion:operations";
export const ACTION_FUSION_LOADED_EVENT = "sol-pi:action-fusion:loaded";

export interface ActionFusionOperations {
	readonly edit?: EditOperations;
	readonly write?: WriteOperations;
	readonly bash?: BashOperations;
	/** Read for the hash guard between the mutation and the command; defaults to `edit.readFile`. */
	readonly readFile?: FileReader;
}

const EDIT_THEN_RUN_DESCRIPTION =
	"Command to run next on this file after the edit succeeds — e.g. run, build, start/restart, install, or check it; optional timeout in seconds. Skipped if the edit fails; a non-zero exit is reported but keeps the edit.";
const WRITE_THEN_RUN_DESCRIPTION =
	"Command to run next on this file after the write succeeds — e.g. run, build, start/restart, install, or check it; optional timeout in seconds. Skipped if the write fails; a non-zero exit is reported but keeps the write.";

export interface ActionFusionOptions {
	/** Optional programmatic bash overrides, primarily for tests and embedded runtimes. */
	readonly bashOptions?: BashToolOptions;
	/** Overrides for the underlying built-in `edit` tool. */
	readonly editOptions?: EditToolOptions;
	/** Overrides for the underlying built-in `write` tool. */
	readonly writeOptions?: WriteToolOptions;
}

/**
 * Built-in tool definitions capture their cwd in closures, so keep one per
 * working directory instead of rebuilding them on every call and every redraw.
 */
function memoizeByCwd<T>(create: (cwd: string) => T): (cwd: string) => T {
	const cache = new Map<string, T>();
	return (cwd) => {
		const cached = cache.get(cwd);
		if (cached) return cached;
		const created = create(cwd);
		cache.set(cwd, created);
		return created;
	};
}

/**
 * Announce the avoided round-trip only when the command actually succeeded,
 * as reported by the fusion itself, never by matching command output. Calls
 * from a codemode script (`<parent id>/<n>`) save no model round-trip of their
 * own: the script already chains tools inside one model call.
 */
function announceSavings(status: ThenRunStatus, toolCallId: string, ctx: ExtensionContext): void {
	if (status !== "succeeded" || isNestedToolCallId(toolCallId)) return;
	showSolPiSavings(ctx, "Action Fusion", "1 model round-trip avoided");
}

/**
 * Show the savings banner on a fused call unless it settled as an error: a
 * failed or skipped command avoided no round-trip. Pi redraws the call row
 * with the settled `isError` as well, so both renderers drop it together.
 */
function showsSavingsBanner(thenRun: unknown, context: { readonly isError?: boolean }): boolean {
	return Boolean(thenRun) && !context.isError;
}

export function createActionFusionExtension(options: ActionFusionOptions = {}): ExtensionFactory {
	const baseEdit = memoizeByCwd((cwd: string) => createEditToolDefinition(cwd, options.editOptions));
	const baseWrite = memoizeByCwd((cwd: string) => createWriteToolDefinition(cwd, options.writeOptions));

	return (pi: ExtensionAPI) => {
		let provided: ActionFusionOperations = {};
		pi.events?.on(ACTION_FUSION_OPERATIONS_EVENT, (data) => {
			provided = (data ?? {}) as ActionFusionOperations;
		});
		pi.events?.emit(ACTION_FUSION_LOADED_EVENT, {});
		// Provided operations win over the programmatic options, and are read on every call.
		const editFor = (cwd: string) =>
			provided.edit ? createEditToolDefinition(cwd, { ...options.editOptions, operations: provided.edit }) : baseEdit(cwd);
		const writeFor = (cwd: string) =>
			provided.write
				? createWriteToolDefinition(cwd, { ...options.writeOptions, operations: provided.write })
				: baseWrite(cwd);
		const bashFor = (): BashToolOptions | undefined =>
			provided.bash ? { ...options.bashOptions, operations: provided.bash } : options.bashOptions;
		const readerFor = (): FileReader | undefined => provided.readFile ?? provided.edit?.readFile;

		const editTemplate = baseEdit(process.cwd());
		const writeTemplate = baseWrite(process.cwd());

		const editParameters = Type.Object({
			...editTemplate.parameters.properties,
			then_run: createThenRunSchema(EDIT_THEN_RUN_DESCRIPTION),
		});
		const writeParameters = Type.Object({
			...writeTemplate.parameters.properties,
			then_run: createThenRunSchema(WRITE_THEN_RUN_DESCRIPTION),
		});

		pi.registerTool<typeof editParameters, EditToolDetails | undefined>({
			...editTemplate,
			parameters: editParameters,
			async execute(toolCallId, input, signal, onUpdate, ctx) {
				const { then_run, ...editInput } = input as typeof input & { then_run?: ThenRunInput };
				const { result, status } = await runFusedMutation({
					toolCallId,
					absolutePath: resolveToolPath(ctx.cwd, input.path),
					thenRun: then_run,
					bashOptions: bashFor(),
					signal,
					ctx,
					readFile: readerFor(),
					mutate: () => editFor(ctx.cwd).execute(toolCallId, editInput, signal, onUpdate, ctx),
				});
				announceSavings(status, toolCallId, ctx);
				return result;
			},
			renderCall: (args, theme, context) => {
				const base = baseEdit(context.cwd).renderCall!(args, theme, context);
				return showsSavingsBanner(args.then_run, context)
					? renderSolPiTool(theme, "Action Fusion", "1 model round-trip avoided", base)
					: base;
			},
			renderResult: (result, resultOptions, theme, context) => {
				const base = baseEdit(context.cwd).renderResult!(result, resultOptions, theme, context);
				return showsSavingsBanner(context.args.then_run, context)
					? renderSolPiTool(theme, "Action Fusion", "1 model round-trip avoided", base)
					: base;
			},
		});

		pi.registerTool<typeof writeParameters, undefined>({
			...writeTemplate,
			parameters: writeParameters,
			async execute(toolCallId, input, signal, onUpdate, ctx) {
				const { then_run, ...writeInput } = input as typeof input & { then_run?: ThenRunInput };
				const { result, status } = await runFusedMutation({
					toolCallId,
					absolutePath: resolveToolPath(ctx.cwd, input.path),
					thenRun: then_run,
					bashOptions: bashFor(),
					signal,
					ctx,
					readFile: readerFor(),
					mutate: () => writeFor(ctx.cwd).execute(toolCallId, writeInput, signal, onUpdate, ctx),
				});
				announceSavings(status, toolCallId, ctx);
				return result;
			},
			renderCall: (args, theme, context) => {
				const base = baseWrite(context.cwd).renderCall!(args, theme, context);
				return showsSavingsBanner(args.then_run, context)
					? renderSolPiTool(theme, "Action Fusion", "1 model round-trip avoided", base)
					: base;
			},
			renderResult: (result, resultOptions, theme, context) => {
				const base = baseWrite(context.cwd).renderResult!(result, resultOptions, theme, context);
				return showsSavingsBanner(context.args.then_run, context)
					? renderSolPiTool(theme, "Action Fusion", "1 model round-trip avoided", base)
					: base;
			},
		});
	};
}

export type { FileReader, ThenRunInput } from "./then-run.ts";
export {
	assertUnchangedBeforeCommand,
	executeMutationThenRun,
	THEN_RUN_FAILED,
	THEN_RUN_SKIPPED,
	THEN_RUN_SUCCEEDED,
} from "./then-run.ts";

export function registerActionFusion(pi: ExtensionAPI): void {
	createActionFusionExtension()(pi);
}

export default registerActionFusion;
