/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

import { describe, expect, it, vi } from "vitest";
import type * as PiCodingAgent from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI, ToolDefinition, ToolRenderers } from "@earendil-works/pi-coding-agent";
import { createActionFusionExtension } from "../src/sol-pi/extensions/action-fusion/index.ts";
import { componentText, plainTheme } from "./helpers.ts";

/**
 * `renderCall` and `renderResult` are optional on Pi's `ToolDefinition`. A
 * Pi-compatible host may ship edit/write without them, so fuse against
 * built-ins that provide everything but the renderers.
 */
vi.mock("@earendil-works/pi-coding-agent", async (importOriginal) => {
	const original = await importOriginal<typeof PiCodingAgent>();
	const stripRenderers = <TArgs extends never[], TTool extends object>(create: (...args: TArgs) => TTool) => {
		return (...args: TArgs): TTool => {
			const { renderCall: _call, renderResult: _result, ...rest } = create(...args) as TTool & ToolRenderers;
			return rest as unknown as TTool;
		};
	};
	return {
		...original,
		createEditToolDefinition: stripRenderers(original.createEditToolDefinition),
		createWriteToolDefinition: stripRenderers(original.createWriteToolDefinition),
	};
});

function loadFusedTools(): { edit: ToolDefinition; write: ToolDefinition } {
	const registered = new Map<string, ToolDefinition>();
	const pi = {
		registerTool: (tool: ToolDefinition) => registered.set(tool.name, tool),
	} as unknown as ExtensionAPI;
	createActionFusionExtension()(pi);
	const edit = registered.get("edit");
	const write = registered.get("write");
	if (!edit || !write) throw new Error("action fusion did not register edit and write");
	return { edit, write };
}

describe("action fusion renderers on a host without built-in renderers", () => {
	const cwd = process.cwd();
	const result = { content: [{ type: "text" as const, text: "ok" }], details: undefined };

	it("renders the savings banner for a fused call without the built-in renderers", () => {
		const { edit, write } = loadFusedTools();
		const cases = [
			{ tool: write, args: { path: "target.ts", content: "export {};\n", then_run: { command: "npm test" } } },
			{
				tool: edit,
				args: { path: "target.ts", edits: [{ oldText: "a", newText: "b" }], then_run: { command: "npm test" } },
			},
		];

		for (const { tool, args } of cases) {
			const context = { args, cwd, isError: false };
			const call = componentText(tool.renderCall!(args, plainTheme, context as never));
			const rendered = componentText(
				tool.renderResult!(result, { expanded: false, isPartial: false }, plainTheme, context as never),
			);

			expect(call).toContain("⚡ SoL-Pi · Action Fusion");
			expect(call).toContain("Money saved · 1 model round-trip avoided");
			expect(call).toContain("target.ts");
			expect(call).not.toContain("npm test");
			expect(rendered).toContain("ok");
			expect(rendered).toContain("Money saved · 1 model round-trip avoided");
		}
	});

	it("renders unfused calls and errors without the built-in renderers", () => {
		const { edit, write } = loadFusedTools();
		for (const tool of [edit, write]) {
			const args = { path: "target.ts", content: "export {};" };
			const context = { args, cwd, isError: true };
			const error = { content: [{ type: "text" as const, text: "mutation failed" }], details: undefined };
			expect(componentText(tool.renderCall!(args, plainTheme, context as never))).toContain("target.ts");
			expect(componentText(tool.renderResult!(error, { expanded: false, isPartial: false }, plainTheme, context as never)))
				.toContain("mutation failed");
		}
	});

	it("omits mutation contents and commands from fallback calls", () => {
		const { edit, write } = loadFusedTools();
		for (const tool of [edit, write]) {
			const args = { path: "target.ts", content: "private-content", edits: [{ oldText: "private-old", newText: "private-new" }], then_run: { command: "private-command" } };
			const call = componentText(tool.renderCall!(args, plainTheme, { args, cwd, isError: false } as never));
			expect(call).toContain("target.ts");
			expect(call).not.toContain("private-");
		}
	});

	it("limits collapsed text and preserves full text and image placeholders when expanded", () => {
		const { edit, write } = loadFusedTools();
		for (const tool of [edit, write]) {
			const args = { path: "target.ts" };
			const context = { args, cwd, isError: true };
			const result = {
				content: [{ type: "text" as const, text: `${"x".repeat(2100)}\nlast line` }, { type: "image" as const, data: "ignored", mimeType: "image/png" }],
				details: undefined,
			};
			const collapsed = componentText(tool.renderResult!(result, { expanded: false, isPartial: false }, plainTheme, context as never));
			const expanded = componentText(tool.renderResult!(result, { expanded: true, isPartial: false }, plainTheme, context as never));
			expect(collapsed).toContain("expand to see more");
			expect(collapsed).not.toContain("last line");
			expect(expanded).toContain("last line");
			expect(expanded).toContain("[image]");
		}
	});
});
