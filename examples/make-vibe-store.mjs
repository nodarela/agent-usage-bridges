// SPDX-License-Identifier: MIT
// Copyright (c) 2026 nodarela
/**
 * Writes a synthetic Mistral Vibe session store, to try the usage reader without real history.
 *
 *   node examples/make-vibe-store.mjs <empty-or-new-directory>
 *   VIBE_HOME=<that-directory>   # then start the patched app
 *
 * Layout: `logs/session/unified/<session>/meta.json` plus `journal/<generation>.jsonl`.
 * Every identifier, model and counter is invented.
 */
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const destination = process.argv[2];
if (!destination) {
  console.error("usage: node make-vibe-store.mjs <empty-or-new-directory>");
  process.exit(1);
}
// Never write over an existing store: it could be a real one.
if (existsSync(destination) && readdirSync(destination).length > 0) {
  console.error(`refusing to write: ${destination} is not empty`);
  process.exit(2);
}

const HOUR_MS = 60 * 60 * 1000;
const DAY_MS = 24 * HOUR_MS;
const now = Date.now();

const sessions = [
  { id: "synthetic-main", daysAgo: 2, model: "mistral-medium-3.5" },
  { id: "synthetic-subagent", daysAgo: 2, model: "mistral-medium-3.5", parent: "synthetic-main" },
  { id: "synthetic-unpriced", daysAgo: 9, model: "example-unlisted-model" },
  { id: "synthetic-old", daysAgo: 60, model: "mistral-medium-3.5" },
];

for (const [index, session] of sessions.entries()) {
  const start = now - session.daysAgo * DAY_MS;
  const callTime = start + HOUR_MS;
  const actionId = `${session.id}-call-1`;
  const usage = {
    input_tokens: 4_000 + index * 500,
    output_tokens: 900,
    total_tokens: 4_900 + index * 500,
    reasoning_tokens: 200,
    cached_input_tokens: 1_500,
    cache_write_tokens: 0,
  };
  const lines = [
    // The result carries the counters; the next input echoes it with the call's own timestamp.
    { sequence: 1, payload: { result: { action_id: actionId, result: { usage } } } },
    {
      sequence: 2,
      payload: {
        input: { command: { action_id: actionId }, determinism: { time_unix_ms: callTime } },
      },
    },
  ];
  const directory = join(destination, "logs", "session", "unified", session.id);
  mkdirSync(join(directory, "journal"), { recursive: true });
  const meta = {
    session_id: session.id,
    ...(session.parent ? { parent_session_id: session.parent } : {}),
    start_time: new Date(start).toISOString(),
    end_time: new Date(start + 2 * HOUR_MS).toISOString(),
    config: { active_model: session.model },
  };
  writeFileSync(join(directory, "meta.json"), `${JSON.stringify(meta, null, 2)}\n`);
  writeFileSync(
    join(directory, "journal", "0001.jsonl"),
    lines.map((line) => `${JSON.stringify(line)}\n`).join(""),
  );
}

console.log(`synthetic store written to ${destination} (${sessions.length} sessions)`);
