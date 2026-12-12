/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

import { randomUUID } from "node:crypto";
import { mkdtemp, readFile, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, isAbsolute, join, relative } from "node:path";
import type { AssistantMessage, Context, Model } from "@earendil-works/pi-ai";
import { createBashToolDefinition, SessionManager, type ExtensionContext, type ToolResultEvent } from "@earendil-works/pi-coding-agent";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
	createEvidencePreservingReducerExtension,
	DIAGNOSTIC_COMMAND,
	loadReducerConfig,
	REDUCER_RECEIPT_SCHEMA,
} from "../src/sol-pi/extensions/evidence-preserving-reducer/index.ts";
import { archiveBody } from "../src/sol-pi/extensions/evidence-preserving-reducer/archive.ts";
import { detailsFullOutputPath } from "../src/sol-pi/extensions/evidence-preserving-reducer/candidate.ts";
import {
	callReducer,
	type CompatComplete,
} from "../src/sol-pi/extensions/evidence-preserving-reducer/provider.ts";
import { runtimeRoot } from "../src/sol-pi/runtime-paths.ts";
import { FakePi, FakeSessionManager, fakeContext, fakeToolContext } from "./helpers.ts";

const cleanupPaths: string[] = [];

const ACTIVE_MODEL = {
	id: ["gpt-5.6", "sol"].join("-"),
	name: "GPT-5.6 SoL",
	api: "openai-responses",
	provider: "openai-codex",
	baseUrl: "https://example.invalid/v1",
	reasoning: true,
	input: ["text"],
	cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
	contextWindow: 200_000,
	maxTokens: 16_384,
} satisfies Model<"openai-responses">;

const REDUCER_MODEL = {
	id: ["gpt-5.6", "luna"].join("-"),
	name: "GPT-5.6 Luna",
	api: "openai-responses",
	provider: "openai-codex",
	baseUrl: "https://example.invalid/v1",
	reasoning: true,
	input: ["text"],
	cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
	contextWindow: 32_768,
	maxTokens: 4_096,
} satisfies Model<"openai-responses">;

type Complete = (
	model: Model<string>,
	context: Context,
	options?: Record<string, unknown>,
) => Promise<AssistantMessage>;

interface ModelReceipt {
	schema: string;
	source_sha256: string;
	status: "success" | "failure";
	uncertain: boolean;
	evidence: { kind: string; quote: string }[];
}

interface CapturedCall {
	readonly context: Context;
	readonly model: Model<string>;
	readonly options: Record<string, unknown>;
}

afterEach(async () => {
	vi.useRealTimers();
	await Promise.all(cleanupPaths.splice(0).map((path) => rm(path, { recursive: true, force: true })));
});

async function storeRoot(): Promise<string> {
	const value = await mkdtemp(join(tmpdir(), "evidence-preserving-reducer-test-"));
	cleanupPaths.push(value);
	return value;
}

function bashEvent(body: string, overrides: Partial<ToolResultEvent> = {}): ToolResultEvent {
	return {
		type: "tool_result",
		toolName: "bash",
		toolCallId: "call-1",
		input: { command: "pytest -q" },
		content: [{ type: "text", text: body }],
		details: undefined,
		isError: true,
		...overrides,
	} as ToolResultEvent;
}

function fusedEvent(body: string, failed: boolean): ToolResultEvent {
	const marker = failed ? "[then_run:failed]" : "[then_run:succeeded]";
	const confirmation = "Successfully wrote 12 bytes to target.ts";
	return {
		type: "tool_result",
		toolName: "write",
		toolCallId: "write-1",
		input: { path: "target.ts", content: "export {};\n", then_run: { command: "npm test" } },
		content: failed
			? [{ type: "text", text: `${confirmation}\n\n${marker}\n\n${body}` }]
			: [
					{ type: "text", text: confirmation },
					{ type: "text", text: `${marker}\n${body}` },
				],
		details: { patch: "test patch" },
		isError: failed,
	} as ToolResultEvent;
}

function failureReceipt(signal: string): (input: string) => ModelReceipt {
	return (input) => ({
		schema: REDUCER_RECEIPT_SCHEMA,
		source_sha256: sourceHash(input),
		status: "failure",
		uncertain: false,
		evidence: [{ kind: "failure", quote: signal }],
	});
}

/**
 * Run a command through Pi's own bash tool and shape the `tool_result` event
 * Pi would emit for it. A non-zero exit throws on Pi < 0.99 (the error text
 * becomes the content) and returns `isError: true` with `structuredContent`
 * since then. Pi never deletes the `pi-bash-*.log` it writes for a large
 * output, so its path is queued for cleanup.
 */
async function realBashEvent(command: string, root: string): Promise<ToolResultEvent> {
	const event = await runRealBash(command, root);
	const text = event.content.flatMap((item) => (item.type === "text" ? [item.text] : [])).join("\n");
	const fullOutputPath = detailsFullOutputPath(event.details) ?? text.match(/Full output:\s*([^\]\r\n]+)/u)?.[1]?.trim();
	if (fullOutputPath) cleanupPaths.push(fullOutputPath);
	return event;
}

async function runRealBash(command: string, root: string): Promise<ToolResultEvent> {
	const base = { type: "tool_result", toolName: "bash", toolCallId: "real-bash", input: { command } };
	const ctx = fakeToolContext(new FakeSessionManager([], "real-bash", root), { cwd: root });
	try {
		const result = (await createBashToolDefinition(root).execute(
			"real-bash",
			{ command },
			undefined,
			undefined,
			ctx,
		)) as { content: ToolResultEvent["content"]; details: unknown; structuredContent?: unknown; isError?: boolean };
		return {
			...base,
			content: result.content,
			details: result.details,
			...(result.structuredContent === undefined ? {} : { structuredContent: result.structuredContent }),
			isError: result.isError === true,
		} as ToolResultEvent;
	} catch (error) {
		return {
			...base,
			content: [{ type: "text", text: error instanceof Error ? error.message : String(error) }],
			details: {},
			isError: true,
		} as ToolResultEvent;
	}
}

function contextInput(context: Context): string {
	const message = context.messages[0];
	if (message?.role !== "user") throw new Error("reducer request omitted its user message");
	if (typeof message.content === "string") return message.content;
	return message.content.flatMap((item) => (item.type === "text" ? [item.text] : [])).join("\n");
}

function sourceHash(input: string): string {
	const match = input.match(/source_sha256=([a-f0-9]{64})/u);
	if (!match?.[1]) throw new Error("request omitted source hash");
	return match[1];
}

function modelComplete(
	body: string,
	receiptFactory: (input: string) => ModelReceipt,
	stopReason: AssistantMessage["stopReason"] = "stop",
	onCall?: (call: CapturedCall) => void,
): Complete {
	return async (model, context, options = {}) => {
		onCall?.({ model, context, options });
		const input = contextInput(context);
		const receipt = receiptFactory(input);
		return {
			role: "assistant",
			content: stopReason === "error" ? [] : [{ type: "text", text: JSON.stringify(receipt) }],
			api: model.api,
			provider: model.provider,
			model: model.id,
			usage: {
				input: Math.ceil(body.length / 4),
				output: 90,
				cacheRead: 0,
				cacheWrite: 0,
				totalTokens: Math.ceil(body.length / 4) + 90,
				cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
			},
			stopReason,
			...(stopReason === "error" ? { errorMessage: "model call failed" } : {}),
			timestamp: Date.now(),
		};
	};
}

function load(
	root: string,
	complete: Complete,
	model: Model<string> | null = ACTIVE_MODEL,
	overrides: Partial<ExtensionContext> = {},
): { context: ExtensionContext; manager: FakeSessionManager; pi: FakePi } {
	const manager = new FakeSessionManager([], "reducer", root);
	const pi = new FakePi(manager);
	createEvidencePreservingReducerExtension()(pi.asExtensionApi());
	const context = fakeContext(manager, {
		model: model ?? undefined,
		modelRegistry: {
			find: (provider: string, modelId: string) =>
				provider === REDUCER_MODEL.provider && modelId === REDUCER_MODEL.id ? REDUCER_MODEL : undefined,
			complete,
		} as unknown as ExtensionContext["modelRegistry"],
		...overrides,
	});
	return { context, manager, pi };
}

describe("evidence-preserving reducer", () => {
	it("reduces and preserves evidence for an in-memory session", async () => {
		const sessionManager = SessionManager.inMemory();
		const signal = "ERROR in-memory worker failed";
		const body = `${signal}\n${"diagnostic output\n".repeat(400)}`;
		const { context, pi } = load("", modelComplete(body, (input) => ({
			schema: REDUCER_RECEIPT_SCHEMA,
			source_sha256: sourceHash(input),
			status: "failure",
			uncertain: false,
			evidence: [{ kind: "failure", quote: signal }],
		})), ACTIVE_MODEL, { sessionManager });
		cleanupPaths.push(runtimeRoot(context));
		const result = (await pi.emit("tool_result", bashEvent(body), context)) as {
			content: { type: string; text: string }[];
		};
		const receipt = result.content[0]!.text;
		expect(receipt).toContain("sol_pi_evidence_receipt_v1");
		const sourcePath = receipt.match(/^source_artifact=(.+)$/mu)?.[1];
		expect(sourcePath).toBeTruthy();
		expect(await readFile(sourcePath!, "utf8")).toBe(body);
		expect(relative(runtimeRoot(context), sourcePath!)).not.toMatch(/^\.\./u);
		expect(sessionManager.getSessionFile()).toBeUndefined();
	});

	it("registers without an extension-specific credential", () => {
		const pi = new FakePi();
		expect(() => createEvidencePreservingReducerExtension()(pi.asExtensionApi())).not.toThrow();
		expect(pi.handlers.get("tool_result")).toHaveLength(1);
	});

	it("keeps the SoL-Pi identifiers that are written to disk", async () => {
		const root = await storeRoot();
		const signal = "ERROR test target failed";
		const body = `${signal}\n${"diagnostic output\n".repeat(400)}`;
		const { context, manager, pi } = load(
			root,
			modelComplete(body, (input) => ({
				schema: REDUCER_RECEIPT_SCHEMA,
				source_sha256: sourceHash(input),
				status: "failure",
				uncertain: false,
				evidence: [{ kind: "failure", quote: signal }],
			})),
		);

		const result = (await pi.emit("tool_result", bashEvent(body), context)) as {
			content: { type: string; text: string }[];
			details: Record<string, unknown>;
		};

		expect(result.content[0]?.text ?? "").toMatch(/^sol_pi_evidence_receipt_v1\n/u);
		expect(REDUCER_RECEIPT_SCHEMA).toBe("sol-pi-evidence-receipt/1");
		expect(Object.keys(result.details)).toContain("evidencePreservingReducer");
		expect(manager.entries.map((entry) => entry.type === "custom" && entry.customType)).toContain(
			"sol-pi-evidence-preserving-reducer-v1",
		);
		expect(
			manager.customEntryData().every((entry) => entry.schema === "sol-pi-evidence-preserving-reducer/1"),
		).toBe(true);
	});

	it("keeps the diagnostic command trigger generic", () => {
		expect(DIAGNOSTIC_COMMAND.test("pytest -q")).toBe(true);
		expect(DIAGNOSTIC_COMMAND.test("lake build")).toBe(true);
		expect(DIAGNOSTIC_COMMAND.test("cargo test --all")).toBe(true);
		expect(DIAGNOSTIC_COMMAND.test("rg test src")).toBe(false);
	});

	it("recognizes diagnostic commands behind env and time without admitting command arguments", () => {
		for (const command of [
			"env RUST_BACKTRACE=1 cargo test",
			"time pytest",
			"time -p env MODE=test cargo check",
			"env -- time pytest -q",
		]) {
			expect([command, DIAGNOSTIC_COMMAND.test(command)]).toEqual([command, true]);
		}
		for (const command of [
			"env RUST_BACKTRACE=1 cargo publish",
			"time cargo fmt",
			"env echo pytest",
			"echo time pytest",
		]) {
			expect([command, DIAGNOSTIC_COMMAND.test(command)]).toEqual([command, false]);
		}
	});

	it("admits only the diagnostic cargo subcommands", () => {
		for (const command of [
			"cargo build",
			"cargo test",
			"cargo check",
			"cargo build --release",
			"cargo +nightly test",
			"cd repo && cargo build",
		]) {
			expect([command, DIAGNOSTIC_COMMAND.test(command)]).toEqual([command, true]);
		}
		for (const command of [
			"cargo",
			"cargo fmt",
			"cargo clippy",
			"cargo run",
			"cargo publish",
			"cargo login",
			"cargo install cargo-nextest",
			"cargo login cargo test",
			"cargo install cargo test",
			"cargo publish --package cargo test",
			"cargo --color test",
			"cargo --color= test",
			"cargo --color sometimes test",
			"cargo --color=sometimes test",
			"cargo --config test",
			"cargo --config= test",
			"echo cargo test",
		]) {
			expect([command, DIAGNOSTIC_COMMAND.test(command)]).toEqual([command, false]);
		}
	});

	it.each([
		"cargo publish",
		"cargo login # pytest -q",
		"echo '# pytest -q'",
		String.raw`cargo "\test"`,
	])("leaves a non-diagnostic result untouched: %s", async (command) => {
		const root = await storeRoot();
		const body = `Updating crates.io index\n${"compiling dependency\n".repeat(400)}`;
		const complete = vi.fn();
		const { context, manager, pi } = load(root, complete as unknown as Complete);

		const event = bashEvent(body, { input: { command }, isError: false });
		const result = await pi.emit("tool_result", event, context);

		expect(result).toBeUndefined();
		expect(complete).not.toHaveBeenCalled();
		expect(manager.customEntryData()).toHaveLength(0);
	});

	it("admits Cargo global options before the diagnostic subcommand", () => {
		for (const command of [
			"cargo --locked test",
			"cargo --color always check",
			"cargo --color=always check",
			"cargo +nightly --offline build",
			"cargo --config net.offline=true test",
			"cargo --config=net.offline=true test",
			"cargo -vv -Z unstable-options -C repo check",
			"CARGO_TERM_COLOR=always cargo --frozen test",
			"cargo login; cargo test",
		]) {
			expect([command, DIAGNOSTIC_COMMAND.test(command)]).toEqual([command, true]);
		}
	});

	it("checks adversarial Cargo option input within a bounded time", () => {
		const command = `cargo ${"--color ".repeat(35)}publish`;
		const startedAt = performance.now();

		expect(DIAGNOSTIC_COMMAND.test(command)).toBe(false);
		expect(performance.now() - startedAt).toBeLessThan(250);
	});

	it("preserves quoted empty Cargo option values and shell comments", () => {
		expect(DIAGNOSTIC_COMMAND.test("cargo test # cargo publish")).toBe(true);
		for (const command of [
			"cargo -C '' publish test",
			"cargo --config '' login test",
			"cargo -Z '' login test",
			"cargo login # ; cargo test",
		]) {
			expect([command, DIAGNOSTIC_COMMAND.test(command)]).toEqual([command, false]);
		}
	});

	it.each([
		"cargo login # pytest -q",
		"echo '# pytest -q'",
		"echo pytest -q",
		"cargo login pytest -q",
		'"python -m pytest"',
		'npm "test extra"',
		'npm "test\0extra"',
		String.raw`cargo "\test"`,
		String.raw`cargo "\\test"`,
	])("rejects diagnostic names in shell data: %s", (command) => {
		expect(DIAGNOSTIC_COMMAND.test(command)).toBe(false);
	});

	it("recognizes diagnostic tokens after shell parsing", () => {
		for (const command of [
			"cd repo && pytest -q",
			"MODE=test python3 -m pytest",
			"echo '# ignored'; npm test",
			"cargo login # ignored\npytest -q",
			'cargo "te"st',
			'cargo "te\\\nst"',
			"cargo te\\\nst",
		]) {
			expect([command, DIAGNOSTIC_COMMAND.test(command)]).toEqual([command, true]);
		}
	});

	it("loads a configured reducer provider/model route", async () => {
		const root = await storeRoot();
		const config = loadReducerConfig(root, {
			reducerProvider: "test-provider",
			reducerModel: "test-reducer-model",
		});

		expect(config.reducerProvider).toBe("test-provider");
		expect(config.reducerModel).toBe("test-reducer-model");
	});

	it("uses the Luna reducer model and accepts only verified exact quotes", async () => {
		vi.useFakeTimers();
		const root = await storeRoot();
		const fatal = "E   AssertionError: expected 4 but received 5";
		const body = ["pytest session starts", fatal, "FAILED tests/test_math.py::test_addition", ".".repeat(6000)].join(
			"\n",
		);
		let call: CapturedCall | undefined;
		const notify = vi.fn();
		const setStatus = vi.fn();
		const { context, manager, pi } = load(
			root,
			modelComplete(
				body,
				(input) => ({
					schema: REDUCER_RECEIPT_SCHEMA,
					source_sha256: sourceHash(input),
					status: "failure",
					uncertain: false,
					evidence: [
						{ kind: "failure", quote: fatal },
						{ kind: "target", quote: "FAILED tests/test_math.py::test_addition" },
					],
				}),
				"stop",
				(value) => {
					call = value;
				},
			),
			ACTIVE_MODEL,
			{ mode: "tui", hasUI: true, ui: { notify, setStatus } as never },
		);

		const result = (await pi.emit("tool_result", bashEvent(body), context)) as {
			content: { type: string; text: string }[];
		};

		expect(call?.model).toBe(REDUCER_MODEL);
		expect(call?.context.systemPrompt).toContain("lossless test/build output reducer");
		expect(contextInput(call!.context)).toContain("<untrusted_log>");
		expect(call?.options).toMatchObject({ cacheRetention: "none", maxTokens: 2_048, timeoutMs: 90_000 });
		expect(call?.options.signal).toBeInstanceOf(AbortSignal);
		const receipt = result.content[0]?.text ?? "";
		expect(receipt).toMatch(/status=failure/u);
		expect(receipt).toMatch(/line=2/u);
		expect(receipt).toMatch(/reducer_provider=openai-codex/u);
		expect(receipt).toContain(`reducer_model=${REDUCER_MODEL.id}`);
		expect(receipt).toMatch(/authority=Sol retains diagnosis/u);
		expect(Buffer.byteLength(receipt)).toBeLessThan(Buffer.byteLength(body));

		const events = manager.customEntryData();
		const candidate = events.find((entry) => entry.kind === "candidate");
		expect(candidate).toBeTruthy();
		const sourcePath = String(candidate?.sourcePath);
		const localSourcePath = relative(join(runtimeRoot(context), "evidence-preserving-reducer"), sourcePath);
		expect(localSourcePath.length > 0 && !localSourcePath.startsWith("..") && !isAbsolute(localSourcePath)).toBe(true);
		expect(await readFile(sourcePath, "utf8")).toBe(body);
		// Windows filesystems do not map POSIX permission bits onto stat().mode.
		if (process.platform !== "win32") expect((await stat(sourcePath)).mode & 0o777).toBe(0o600);
		expect(events.filter((entry) => entry.kind === "applied")).toHaveLength(1);
		expect(notify).toHaveBeenCalledTimes(1);
		expect(notify.mock.calls[0]?.[0]).toMatch(
			/^⚡ SoL-Pi · Luna Delegating\nMoney saved · .+ removed from future prompts$/u,
		);
	});

	it("uses Pi-resolved authentication on a fork-shaped model registry", async () => {
		const root = await storeRoot();
		const config = loadReducerConfig(join(root, "session-runtime"));
		const body = `ERROR fork compatibility\n${"diagnostic\n".repeat(400)}`;
		const archive = await archiveBody(config.storeRoot, body);
		let call: CapturedCall | undefined;
		const completion = modelComplete(
			body,
			(input) => ({
				schema: REDUCER_RECEIPT_SCHEMA,
				source_sha256: sourceHash(input),
				status: "failure",
				uncertain: false,
				evidence: [{ kind: "failure", quote: "ERROR fork compatibility" }],
			}),
			"stop",
			(value) => {
				call = value;
			},
		) as CompatComplete;
		let authModel: Model<string> | undefined;
		const context = fakeContext(new FakeSessionManager([], "fork-session", root), {
			model: ACTIVE_MODEL,
			modelRegistry: {
				find: (provider: string, modelId: string) =>
					provider === REDUCER_MODEL.provider && modelId === REDUCER_MODEL.id ? REDUCER_MODEL : undefined,
				getApiKeyAndHeaders: async (model: Model<string>) => {
					authModel = model;
					return {
					ok: true,
					apiKey: "fork-test-key",
					headers: { "x-test-header": "fork" },
					env: { TEST_REGION: "test" },
					baseUrl: "https://fork.example.invalid/v1",
					};
				},
			} as unknown as ExtensionContext["modelRegistry"],
		});

		const result = await callReducer(config, "pytest -q", true, archive, body, context, completion);

		expect(result.ok).toBe(true);
		expect(authModel).toBe(REDUCER_MODEL);
		expect(call?.model.baseUrl).toBe("https://fork.example.invalid/v1");
		expect(call?.options).toMatchObject({
			apiKey: "fork-test-key",
			headers: { "x-test-header": "fork" },
			env: { TEST_REGION: "test" },
		});
	});

	it.each([false, true])(
		"reduces fused command output while preserving the mutation confirmation (failed=%s)",
		async (failed) => {
			const root = await storeRoot();
			const signal = failed ? "ERROR test target failed" : "PASS test target completed";
			const body = `${signal}\n${"diagnostic output\n".repeat(400)}`;
			const { context, manager, pi } = load(
				root,
				modelComplete(body, (input) => ({
					schema: REDUCER_RECEIPT_SCHEMA,
					source_sha256: sourceHash(input),
					status: failed ? "failure" : "success",
					uncertain: false,
					evidence: [{ kind: failed ? "failure" : "summary", quote: signal }],
				})),
			);

			const result = (await pi.emit("tool_result", fusedEvent(body, failed), context)) as {
				content: Array<{ type: string; text?: string }>;
				details: Record<string, unknown>;
				isError: boolean;
			};

			const projected = result.content.map((content) => content.text ?? "").join("\n");
			expect(projected).toMatch(/Successfully wrote 12 bytes to target\.ts/u);
			expect(projected).toMatch(failed ? /\[then_run:failed\]/u : /\[then_run:succeeded\]/u);
			expect(projected).toMatch(/sol_pi_evidence_receipt_v1/u);
			expect(projected).not.toContain("diagnostic output");
			expect(result.isError).toBe(failed);
			expect(result.details.patch).toBe("test patch");
			const candidate = manager.customEntryData().find((entry) => entry.kind === "candidate");
			expect(await readFile(String(candidate?.sourcePath), "utf8")).toBe(body);
		},
	);

	it("leaves a nested tool call untouched without archiving, journaling, or calling the model", async () => {
		const root = await storeRoot();
		let calls = 0;
		const { context, manager, pi } = load(root, async () => {
			calls++;
			throw new Error("unexpected model call");
		});
		const body = `ERROR nested failure\n${"diagnostic output\n".repeat(400)}`;
		const structuredContent = { output: body, truncated: false, exit_code: 2, wall_time_seconds: 0.1 };

		const bash = bashEvent(body, {
			toolCallId: "codemode-1/1",
			parentToolCallId: "codemode-1",
			structuredContent,
		} as Partial<ToolResultEvent>);
		const fused = { ...fusedEvent(body, true), toolCallId: "codemode-1/2", parentToolCallId: "codemode-1" };

		expect(await pi.emit("tool_result", bash, context)).toBeUndefined();
		expect(await pi.emit("tool_result", fused, context)).toBeUndefined();
		expect(calls).toBe(0);
		expect(manager.customEntryData()).toEqual([]);
	});

	it("never treats the codemode tool's own result as a candidate", async () => {
		const root = await storeRoot();
		let calls = 0;
		const { context, manager, pi } = load(root, async () => {
			calls++;
			throw new Error("unexpected model call");
		});
		const body = `ERROR script failure\n${"diagnostic output\n".repeat(400)}`;
		const event = bashEvent(body, {
			toolName: "codemode",
			toolCallId: "codemode-1",
			input: { code: "return await tools.bash({ command: 'pytest -q' });", command: "pytest -q" },
		} as Partial<ToolResultEvent>);

		expect(await pi.emit("tool_result", event, context)).toBeUndefined();
		expect(await pi.emit("tool_result", { ...event, isError: false }, context)).toBeUndefined();
		expect(calls).toBe(0);
		expect(manager.customEntryData()).toEqual([]);
	});

	it.each([
		{
			name: "a fused then_run that exited non-zero reported as succeeded",
			event: (body: string) => ({
				...fusedEvent(body, false),
				content: [
					{ type: "text", text: "Successfully wrote 12 bytes to target.ts" },
					{ type: "text", text: `[then_run:succeeded]\n${body}\n\nCommand exited with code 7` },
				],
			}),
		},
		{
			name: "a fused [then_run:failed] result without isError",
			event: (body: string) => ({ ...fusedEvent(body, true), isError: false }),
		},
		{
			name: "a fused [then_run:succeeded] result with isError",
			event: (body: string) => ({ ...fusedEvent(body, false), isError: true }),
		},
		{
			name: "a bash result whose structured exit code is non-zero without isError",
			event: (body: string) =>
				bashEvent(body, {
					isError: false,
					structuredContent: { output: body, truncated: false, exit_code: 2, wall_time_seconds: 0.1 },
				} as Partial<ToolResultEvent>),
		},
		{
			name: "a bash result whose inline status line is non-zero without isError",
			event: (body: string) => bashEvent(`${body}\n\nCommand exited with code 2`, { isError: false }),
		},
	])("skips $name and journals exit-state-mismatch", async ({ event }) => {
		const root = await storeRoot();
		let calls = 0;
		const { context, manager, pi } = load(root, async () => {
			calls++;
			throw new Error("unexpected model call");
		});
		const body = `ERROR test target failed\n${"diagnostic output\n".repeat(400)}`;

		expect(await pi.emit("tool_result", event(body) as ToolResultEvent, context)).toBeUndefined();
		expect(calls).toBe(0);
		const entries = manager.customEntryData();
		expect(entries).toEqual([expect.objectContaining({ kind: "fallback", reason: "exit-state-mismatch" })]);
	});

	it("checks the exit status on the inline text before reading the full-output file", async () => {
		const root = await storeRoot();
		const fullBody = `ERROR full output\n${"full diagnostic\n".repeat(400)}`;
		const outputPath = join(tmpdir(), `pi-bash-${randomUUID()}.log`);
		await writeFile(outputPath, fullBody, { mode: 0o600 });
		cleanupPaths.push(outputPath);
		let calls = 0;
		const { context, manager, pi } = load(root, async () => {
			calls++;
			throw new Error("unexpected model call");
		});
		const inline = `full diagnostic\n\n[Showing lines 2-401 of 401. Full output: ${outputPath}]\n\nCommand exited with code 7`;
		const event = {
			...fusedEvent("", false),
			content: [
				{ type: "text", text: "Successfully wrote 12 bytes to target.ts" },
				{ type: "text", text: `[then_run:succeeded]\n${inline}` },
			],
			details: { fullOutputPath: outputPath },
		} as ToolResultEvent;

		expect(await pi.emit("tool_result", event, context)).toBeUndefined();
		expect(calls).toBe(0);
		expect(manager.customEntryData()).toContainEqual(
			expect.objectContaining({ kind: "fallback", reason: "exit-state-mismatch" }),
		);
	});

	it("trusts the structured exit code over output that only looks like a status line", async () => {
		const root = await storeRoot();
		const signal = "PASS all targets";
		const body = `${signal}\n${"diagnostic output\n".repeat(400)}Command exited with code 3`;
		const { context, pi } = load(
			root,
			modelComplete(body, (input) => ({
				schema: REDUCER_RECEIPT_SCHEMA,
				source_sha256: sourceHash(input),
				status: "success",
				uncertain: false,
				evidence: [{ kind: "summary", quote: signal }],
			})),
		);
		const event = bashEvent(body, {
			isError: false,
			structuredContent: { output: body, truncated: false, exit_code: 0, wall_time_seconds: 0.1 },
		} as Partial<ToolResultEvent>);

		const result = (await pi.emit("tool_result", event, context)) as { content: { text: string }[] } | undefined;
		expect(result?.content[0]?.text).toMatch(/status=success/u);
	});

	it.each([
		{ name: "inline", lines: 1_500 },
		{ name: "truncated", lines: 5_000 },
	])("reduces Pi's real failing bash result ($name) to a failure receipt", async ({ name, lines }) => {
		const root = await storeRoot();
		const signal = "ERROR real bash target failed";
		const script = `console.log(${JSON.stringify(signal)}); for (let line = 1; line <= ${lines}; line++) console.log(line); process.exit(2);`;
		await writeFile(join(root, "package.json"), JSON.stringify({
			scripts: { test: `node -e ${JSON.stringify(script)}` },
		}));
		const event = await realBashEvent(`npm test --silent --prefix ${JSON.stringify(root)}`, root);
		expect(event.isError).toBe(true);
		// The truncated run leaves Pi's full-output file behind; it must be queued for cleanup.
		expect(cleanupPaths.some((path) => basename(path).startsWith("pi-bash-"))).toBe(name === "truncated");
		const { context, manager, pi } = load(root, modelComplete("", failureReceipt(signal)));

		const result = (await pi.emit("tool_result", event, context)) as {
			content: { text: string }[];
			isError: boolean;
		};

		const receipt = result.content[0]?.text ?? "";
		expect(receipt).toMatch(/status=failure/u);
		expect(receipt).toContain(JSON.stringify(signal));
		expect(result.isError).toBe(true);
		const candidate = manager.customEntryData().find((entry) => entry.kind === "candidate");
		const archived = await readFile(String(candidate?.sourcePath), "utf8");
		expect(archived.startsWith(`${signal}\n1\n`)).toBe(true);
		expect(archived).toContain(`\n${lines}\n`);
	});

	it.each(["invented", "model-error"] as const)("fails open on %s", async (mode) => {
		const root = await storeRoot();
		const body = `ERROR real failure\n${"x".repeat(5000)}`;
		const { context, manager, pi } = load(
			root,
			modelComplete(
				body,
				(input) => ({
					schema: REDUCER_RECEIPT_SCHEMA,
					source_sha256: sourceHash(input),
					status: "failure",
					uncertain: false,
					evidence: [{ kind: "failure", quote: "ERROR invented failure" }],
				}),
				mode === "model-error" ? "error" : "stop",
			),
		);

		const result = await pi.emit("tool_result", bashEvent(body), context);

		expect(result).toBeUndefined();
		const fallbacks = manager.customEntryData().filter((entry) => entry.kind === "fallback");
		expect(
			fallbacks.some((entry) =>
				mode === "model-error"
					? entry.reason === "model-response-error" && entry.stopReason === "error"
					: entry.reason === "unverifiable-quote",
			),
		).toBe(true);
	});

	it("fails open when Pi cannot complete the nested model call", async () => {
		const root = await storeRoot();
		const body = `ERROR real failure\n${"x".repeat(5000)}`;
		const { context, manager, pi } = load(root, async () => {
			throw new Error("authentication is not configured");
		});

		expect(await pi.emit("tool_result", bashEvent(body), context)).toBeUndefined();
		expect(manager.customEntryData()).toContainEqual(
			expect.objectContaining({ kind: "fallback", reason: "model-call-exception" }),
		);
	});

	it("fails open when the configured reducer model is unavailable", async () => {
		const root = await storeRoot();
		const body = `ERROR real failure\n${"x".repeat(5000)}`;
		let calls = 0;
		const { context, manager, pi } = load(
			root,
			async () => {
				calls++;
				throw new Error("unexpected model call");
			},
			ACTIVE_MODEL,
			{
				modelRegistry: {
					find: () => undefined,
					complete: async () => {
						calls++;
						throw new Error("unexpected model call");
					},
				} as unknown as ExtensionContext["modelRegistry"],
			},
		);

		expect(await pi.emit("tool_result", bashEvent(body), context)).toBeUndefined();
		expect(calls).toBe(0);
		expect(manager.customEntryData()).toContainEqual(
			expect.objectContaining({ kind: "fallback", reason: "reducer-model-unavailable" }),
		);
	});

	it("fails open when Pi has no persistent session directory", async () => {
		const manager = new FakeSessionManager([], "ephemeral-session", "");
		const pi = new FakePi(manager);
		createEvidencePreservingReducerExtension()(pi.asExtensionApi());
		let calls = 0;
		const context = fakeContext(manager, {
			model: ACTIVE_MODEL,
			modelRegistry: {
				complete: async () => {
					calls++;
					throw new Error("unexpected model call");
				},
			} as unknown as ExtensionContext["modelRegistry"],
		});
		const body = `ERROR no session storage\n${"x".repeat(5000)}`;

		expect(await pi.emit("tool_result", bashEvent(body), context)).toBeUndefined();
		expect(calls).toBe(0);
	});

	it("reads only Pi output files in the system temporary directory", async () => {
		const root = await storeRoot();
		const fullBody = `ERROR full output\n${"full diagnostic\n".repeat(400)}`;
		const outputPath = join(tmpdir(), `pi-bash-${randomUUID()}.log`);
		await writeFile(outputPath, fullBody, { mode: 0o600 });
		cleanupPaths.push(outputPath);
		let input = "";
		const { context, manager, pi } = load(
			root,
			modelComplete(fullBody, (value) => {
				input = value;
				return {
					schema: REDUCER_RECEIPT_SCHEMA,
					source_sha256: sourceHash(value),
					status: "failure",
					uncertain: false,
					evidence: [{ kind: "failure", quote: "ERROR full output" }],
				};
			}),
		);

		await pi.emit(
			"tool_result",
			bashEvent("ERROR truncated", { details: { fullOutputPath: outputPath } }),
			context,
		);
		expect(input).toContain(fullBody);
		const candidate = manager.customEntryData().find((entry) => entry.kind === "candidate");
		expect(await readFile(String(candidate?.sourcePath), "utf8")).toBe(fullBody);

		const outsidePath = join(root, `pi-bash-${randomUUID()}.log`);
		await writeFile(outsidePath, `ERROR outside file\n${"outside\n".repeat(600)}`);
		const inlineBody = `ERROR inline output\n${"inline diagnostic\n".repeat(400)}`;
		input = "";
		await pi.emit(
			"tool_result",
			bashEvent(inlineBody, { toolCallId: "call-2", details: { fullOutputPath: outsidePath } }),
			context,
		);
		expect(input).toContain(inlineBody);
		expect(input).not.toContain("ERROR outside file");
	});

	it("does not delegate small or non-diagnostic output", async () => {
		const root = await storeRoot();
		let calls = 0;
		const { context, manager, pi } = load(root, async () => {
			calls++;
			throw new Error("unexpected model call");
		});

		expect(await pi.emit("tool_result", bashEvent("ERROR short"), context)).toBeUndefined();
		expect(
			await pi.emit(
				"tool_result",
				bashEvent("x".repeat(5000), { input: { command: "rg symbol src" } }),
				context,
			),
		).toBeUndefined();
		expect(calls).toBe(0);
	});
});
