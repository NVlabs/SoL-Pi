/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// Bound one shell invocation without prescribing a research or replanning workflow.
export function coordinatorShell(base, limit = 60, audit = () => {}, observeLimit = 0) {
  // observeLimit > 0 (coordinator_long_wait): a bare controller observe may block up to that long.
  const waitText = observeLimit > 0
    ? `Use coordinator_cli.py observe with wait_seconds up to ${observeLimit - 60} for event-aware waiting; it returns as soon as feedback, a decision or a newly idle worker appears.`
    : 'Use coordinator_cli.py observe with wait_seconds <= 30 for event-aware waiting.';
  return {
    ...base,
    description: `${base.description}\nCoordinator shell: hard ${limit}-second wall-clock limit${observeLimit > 0 ? ` (${observeLimit}s for a single observe)` : ''}. ${waitText} Read controller output unfiltered.`,
    async execute(id, args, signal, onUpdate) {
      const command = args.command ?? '';
      const sleep = /(?:^|[;&|\n])\s*(?:(?:\/usr)?\/bin\/)?sleep\s/.test(command);
      const filtered = command.includes('coordinator_cli.py') && /\|\s*(?:head|tail|grep|rg|jq|python\d*)\b/.test(command);
      // Only one standalone controller observe may use the long bound; compound commands keep the short one.
      const observing = observeLimit > 0 && /^\s*(?:cd\s+\S+\s*&&\s*)?\S*python[0-9.]*\s+\S*coordinator_cli\.py\s+observe\b[^;&|\n]*$/.test(command);
      // observe chained with other commands (e.g. `observe; cat job.log`) would be cut at the short bound, which turns
      // waiting into polling every minute; observe's watch option covers the coordinator's own background jobs.
      const compound = observeLimit > 0 && !observing && /coordinator_cli\.py\s+observe\b/.test(command);
      if (sleep || filtered) {
        const reason = sleep ? 'blocking_sleep' : 'filtered_controller_output';
        audit({reason, blocked: true});
        const waitSeconds = observeLimit > 0 ? observeLimit - 60 : 30;
        return {content: [{type: 'text', text: `Coordinator command blocked: ${reason}. Remain available to the team. Use coordinator_cli.py observe --json '{"wait_seconds":${waitSeconds}}' only when no actionable work is available. Read the entire controller response, including notifications and decisions. Do not filter it or replace the wait with another blocking sleep.`}], details: {blocked: true, reason}};
      }
      if (compound) {
        audit({reason: 'compound_observe', blocked: true});
        return {content: [{type: 'text', text: `Coordinator command blocked: compound_observe. Run observe as a command of its own; chained with other commands it is cut at ${limit} seconds. To also wake when your own background job ends, pass its process ID or result file: observe --json '{"wait_seconds":${observeLimit - 60},"watch":[12345,"/tmp/job/result.json"]}' (a file wakes the wait once it has changed and then stayed unchanged for 30 s; the response shows each watched file's end). Read other output with separate commands.`}], details: {blocked: true, reason: 'compound_observe'}};
      }
      const requested = args.timeout;
      const bound = observing ? observeLimit : limit;
      const timeout = Number.isFinite(requested) && requested > 0 ? Math.min(requested, bound) : bound;
      audit({timeout_seconds: timeout, requested_timeout_seconds: requested ?? null});
      const guidance = `Coordinator shell is bounded to ${limit} seconds. Observe current state before retrying mutations; earlier actions may already have succeeded. Delegate substantive work and use the event-aware controller wait instead of blocking${observeLimit > 0 ? '; to wait for your own background job, start it in the background and pass its process ID or result file to observe as watch' : ''}.`;
      let result;
      try { result = await base.execute(id, {...args, timeout}, signal, onUpdate); }
      catch (error) {
        throw new Error(`${error.message}\n${guidance}`);
      }
      // Pi >= 1.0 bash returns a failed command as an isError result instead of throwing.
      if (result?.isError === true) {
        const content = [...(result.content ?? [])];
        const last = content.findLastIndex(block => block.type === 'text');
        if (last >= 0) content[last] = {...content[last], text: `${content[last].text}\n${guidance}`};
        else content.push({type: 'text', text: guidance});
        return {...result, content};
      }
      return result;
    },
  };
}
