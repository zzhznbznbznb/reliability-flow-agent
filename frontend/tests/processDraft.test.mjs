import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  FLOW_MODE_EDIT,
  FLOW_MODE_NEW,
  createBlankProcessDraft,
} from "../src/processDraft.js";
import { buildFixedLayout } from "../src/flow/nested.js";

test("new flow draft is completely blank", () => {
  const draft = createBlankProcessDraft();
  assert.equal(draft.schema_version, "process-ir/1.0");
  assert.equal(draft.name, "未命名流程");
  assert.deepEqual(draft.nodes, []);
  assert.deepEqual(draft.edges, []);
  assert.equal(draft.start_node_id, "");
  assert.deepEqual(draft.end_node_ids, []);
  const laidOut = buildFixedLayout(draft);
  assert.deepEqual(laidOut.nodes, []);
  assert.deepEqual(laidOut.edges, []);
  assert.equal(laidOut.start_node_id, "");
  assert.deepEqual(laidOut.end_node_ids, []);
});

test("each new flow draft is an independent object", () => {
  const first = createBlankProcessDraft("A");
  const second = createBlankProcessDraft("B");
  assert.notEqual(first, second);
  first.nodes.push({ id: "x" });
  assert.deepEqual(second.nodes, []);
});

test("new and edit modes are explicit", () => {
  assert.equal(FLOW_MODE_NEW, "new");
  assert.equal(FLOW_MODE_EDIT, "edit");
  assert.notEqual(FLOW_MODE_NEW, FLOW_MODE_EDIT);
});

const appSource = readFileSync(
  new URL("../src/App.jsx", import.meta.url),
  "utf8",
);
const projectPanelSource = readFileSync(
  new URL("../src/components/ProjectPanel.jsx", import.meta.url),
  "utf8",
);

test("app creates a blank independent flow and isolates agent context", () => {
  assert.match(appSource, /createBlankProcessDraft/);
  assert.match(appSource, /resetAgentConversation/);
  assert.match(appSource, /setAgentSessionId\(null\)/);
  assert.match(appSource, /flowMode === FLOW_MODE_NEW/);
  assert.match(appSource, /current_process: null/);
  assert.match(appSource, /rfa\.currentProcessId/);
  assert.match(appSource, /rfa\.flowMode/);
  assert.match(appSource, /setProject\(emptyProject\(\)\)/);
  assert.match(appSource, /forceCreate/);
});

test("project panel exposes new-flow and process switching entry points", () => {
  assert.match(projectPanelSource, /新建流程图/);
  assert.match(projectPanelSource, /onNewProcess/);
  assert.match(projectPanelSource, /id="active-process"/);
  assert.match(projectPanelSource, /onOpenProcess/);
});
