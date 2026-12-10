import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(
  new URL("../src/components/AgentPanel.jsx", import.meta.url),
  "utf8",
);

test("use-template fills the new structured requirement", () => {
  for (const phrase of [
    "1. 流程块：",
    "贮存子流程",
    "运输流程",
    "安装流程",
    "值班子流程",
    "开始 → 贮存 → 运输 → 安装 → 值班 → 结束",
    "仅贮存和值班采用嵌套子流程，运输和安装采用普通任务节点",
    "安装维修后暂定直接返回测试，是否重新安装待确认",
  ]) {
    assert.ok(source.includes(phrase), `missing template phrase: ${phrase}`);
  }
});

test("template replaces the previous guide text instead of appending", () => {
  assert.ok(!source.includes("请用日常语言描述你希望建立的业务流程"));
  assert.equal(source.includes("FLOW_REQUIREMENT_TEMPLATE +"), false);
});

test("use-template only fills the input and never sends or confirms", () => {
  const start = source.indexOf("const insertTemplate");
  const end = source.indexOf("const statusText");
  assert.ok(start >= 0 && end > start);
  const handler = source.slice(start, end);
  assert.ok(handler.includes("setInput(FLOW_REQUIREMENT_TEMPLATE)"));
  assert.ok(handler.includes("textareaRef.current"));
  assert.ok(!handler.includes("onSend"));
  assert.ok(!handler.includes("submit("));
  assert.ok(!handler.includes("window.confirm"));
});

test("use-template button stays wired to the fill handler", () => {
  assert.ok(source.includes("onClick={insertTemplate}"));
  assert.ok(source.includes("使用模板"));
});

test("composer supports a constrained Mermaid text attachment", () => {
  for (const phrase of [
    'const MERMAID_FILE_TYPES = ".mmd,.mermaid,.txt,text/plain"',
    "MAX_MERMAID_BYTES = 128 * 1024",
    "仅支持 Mermaid 纯文本文件",
    "Mermaid · {mermaidFile.name}",
    "附加 Mermaid",
  ]) {
    assert.ok(source.includes(phrase), `missing Mermaid attachment behavior: ${phrase}`);
  }
});

test("Agent messages render sanitized Markdown with Mermaid code blocks", () => {
  const renderer = readFileSync(
    new URL("../src/components/AgentMessageContent.jsx", import.meta.url),
    "utf8",
  );
  for (const phrase of [
    'import DOMPurify from "dompurify"',
    'import { marked } from "marked"',
    'import("mermaid")',
    'class="agent-mermaid"',
    'securityLevel: "strict"',
    "Mermaid 渲染失败",
  ]) {
    assert.ok(renderer.includes(phrase), `missing renderer behavior: ${phrase}`);
  }
  assert.ok(source.includes("<AgentMessageContent"));
});
