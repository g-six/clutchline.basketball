import { test } from "node:test";
import assert from "node:assert/strict";
import { progressMonitor, describeProgress } from "./progress.mjs";

test("progress follows the task cursor, ignores noise and reports quiet intervals", () => {
  let time = 0;
  const lines = [],
    cursors = [];
  const read = (task, cursor) => {
    assert.equal(task, "demo");
    cursors.push(cursor);
    return {
      nextForwardToken: "f/1",
      events: [
        { message: "unstructured sensitive details" },
        {
          message:
            '{"message":"chunk_start","index":1,"total":4,"start":203,"end":383}',
        },
        { message: '{"message":"gemini_analysis","url":"secret"}' },
      ],
    };
  };
  const poll = progressMonitor("demo", {
    enabled: true,
    read,
    print: (x) => lines.push(x),
    now: () => time,
  });
  poll("PENDING");
  poll("RUNNING");
  time = 15000;
  poll("RUNNING");
  time = 60000;
  poll("RUNNING");
  assert.deepEqual(cursors, [undefined, "f/1", "f/1"]);
  assert.equal(
    lines.filter((x) => x.includes("Chunk 2/4 · 03:23–06:23")).length,
    1,
  );
  assert.match(lines.at(-1), /01:00.*RUNNING.*Gemini analysis/);
  assert.doesNotMatch(lines.join(" "), /secret|sensitive/);
});

test("missing CloudWatch permissions do not stop ECS monitoring", () => {
  let time = 0;
  const lines = [];
  const poll = progressMonitor("demo", {
    enabled: true,
    read: () => {
      throw Error("hidden");
    },
    print: (x) => lines.push(x),
    now: () => time,
  });
  poll("RUNNING");
  time = 61000;
  poll("RUNNING");
  poll("STOPPED");
  assert.equal(lines.filter((x) => x.includes("logs:GetLogEvents")).length, 1);
  assert.match(lines.at(-1), /STOPPED/);
});

test("checkpoint and download percentages use real counts", () => {
  assert.match(
    describeProgress({
      message: "chunk_complete",
      index: 1,
      total: 4,
      end: 383,
      event_count: 13,
      resumed: true,
    }),
    /2\/4.*50%.*06:23.*reused checkpoint.*13 events/,
  );
  assert.match(
    describeProgress({ message: "chunk_complete", index: 0, event_count: 5 }),
    /Chunk 1 · saved/,
  );
  assert.match(
    describeProgress({
      message: "download",
      received: 1048576,
      total: 4194304,
    }),
    /1.0 MiB.*25%/,
  );
  assert.doesNotMatch(
    describeProgress({ message: "download", received: 1048576, total: 0 }),
    /%/,
  );
});
