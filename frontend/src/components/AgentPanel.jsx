import { useEffect, useRef, useState } from "react";
import AgentMessageContent from "./AgentMessageContent";

const QUICK_COMMANDS = [
  "创建一个装备保障流程，包含任务准备、执行任务、任务结束，依次执行。",
  "解释当前流程的结构和风险点。",
  "检查当前流程，并告诉我需要补充哪些信息。",
];

const PLACEHOLDER =
  "直接用自然语言描述业务需求，例如：装备完成任务后进行检查，如果正常则结束，如果发现故障则进入维修，维修完成后重新执行任务。";

const MERMAID_FILE_TYPES = ".mmd,.mermaid,.txt,text/plain";
const MAX_MERMAID_BYTES = 128 * 1024;

const FLOW_REQUIREMENT_TEMPLATE = `请根据以下结构化需求建模业务流程。

1. 流程块：
- 主流程：开始、贮存、运输、装舰、值班、结束。
- 贮存子流程：贮存活动、测试、故障判断、维修。
- 运输流程：运输活动、测试、故障判断、维修。
- 装舰流程：装舰、测试、故障判断、下舰、维修。
- 值班子流程：值班活动、测试、故障判断、维修。

2. 流程关系：
- 主流程：开始 → 贮存 → 运输 → 装舰 → 值班 → 结束。
- 贮存：活动 → 测试 → 故障判断；发现故障 → 维修 → 活动；未发现故障 → 活动；达到子流程总时长后退出。
- 运输：活动 → 测试 → 故障判断；发现故障 → 维修 → 测试；未发现故障 → 退出运输，进入装舰。
- 装舰：装舰 → 测试 → 故障判断；发现故障 → 下舰 → 维修 → 测试；未发现故障 → 值班。
- 值班：活动 → 测试 → 故障判断；发现故障 → 维修 → 活动；未发现故障 → 活动；达到子流程总时长后退出。

3. 建模约束：
- 仅贮存和值班采用嵌套子流程，运输和装舰采用普通任务节点。
- 故障率配置在贮存和值班阶段，检测率配置在测试节点，维修时间配置在维修节点，参数由用户后续填写。
- 所有维修完成后清零累计故障暴露时间。
- 装舰维修后暂定直接返回测试，是否重新装舰待确认。`;

const TOOL_LABELS = {
  get_project_capabilities: "读取项目能力",
  get_process_ir_schema: "读取 Process IR Schema",
  get_reliability_ir_schema: "读取 Reliability IR Schema",
  list_process_models: "列出已保存流程",
  get_process_model: "读取已保存流程",
  get_reliability_config: "读取可靠性配置",
  analyze_requirements: "分析长文本需求",
  validate_process_model: "校验 Process IR",
  validate_reliability_model: "校验 Reliability IR",
  simulation_result: "仿真评估结果已记录",
};

const STATUS_LABELS = {
  disconnected: "未连接",
  connecting: "正在连接后端 Agent",
  ready: "已连接 Pi Agent",
  idle: "Agent 空闲",
  sending: "正在发送",
  running: "Agent 正在处理",
  retrying: "Provider 重试中",
  reconnecting: "事件流重连中",
  error: "Agent 异常",
  cancelled: "已取消",
};

function toolLabel(name) {
  return TOOL_LABELS[name] || name || "工具";
}

function validationIssues(validation) {
  return Array.isArray(validation?.issues) ? validation.issues : [];
}

function isStructureValid(validation) {
  if (!validation) return false;
  if (typeof validation.structure_valid === "boolean") {
    return validation.structure_valid;
  }
  return validation.valid === true;
}

function isCoverageComplete(validation, coverage) {
  const value = coverage || validation?.coverage;
  if (!value) return true;
  return value.covered !== false;
}

function canApplyProposal(validation, coverage, applied) {
  if (applied) return false;
  if (!isStructureValid(validation)) return false;
  if (validation?.valid === false) return false;
  return isCoverageComplete(validation, coverage);
}

function ValidationLine({ validation }) {
  if (!validation) {
    return <span className="agent-proposal-muted">尚未收到后端校验结果</span>;
  }
  const issues = validationIssues(validation);
  const errors = issues.filter((issue) => issue.severity === "error");
  const warnings = issues.filter((issue) => issue.severity === "warning");
  const structureValid = isStructureValid(validation);
  const label = structureValid
    ? validation.config_pending
      ? `结构校验通过，仿真参数待配置（${warnings.length} 项提示）`
      : "后端校验通过"
    : `结构校验未通过（${errors.length} 个错误）`;
  return (
    <span className={`agent-validation ${structureValid ? "good" : "bad"}`}>
      {label}
    </span>
  );
}

function RequirementAnalysisMessage({ message }) {
  const analysis = message.analysis || {};
  const ambiguities = Array.isArray(analysis.ambiguities)
    ? analysis.ambiguities
    : [];
  const issues = validationIssues(message.validation);
  const valid = message.valid ?? message.validation?.valid;
  return (
    <div className="agent-analysis">
      <div className="agent-proposal-head">
        <div>
          <strong>需求理解</strong>
        </div>
        <span className={`pill ${valid ? "good" : "bad"}`}>
          {valid ? "分析可用于建模" : "分析需修正"}
        </span>
      </div>
      {analysis.summary && <p>{analysis.summary}</p>}
      <p className="agent-proposal-meta">
        {message.stepCount} 步骤 · {message.branchCount} 关系 · 待澄清{" "}
        {message.ambiguityCount} 项（阻塞 {message.blockingCount} 项）
      </p>
      <ValidationLine validation={message.validation} />
      {issues.length > 0 && <p>部分仿真参数尚未填写，可先查看流程草稿。</p>}
      {ambiguities.length > 0 && (
        <ul className="agent-issue-list">
          {ambiguities.map((item) => (
            <li
              key={item.id}
              className={item.blocks_generation ? "error" : "warning"}
            >
              {item.question}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ClarificationMessage({ message }) {
  const questions = Array.isArray(message.questions) ? message.questions : [];
  return (
    <div className="agent-clarification">
      <div className="agent-proposal-head">
        <div>
          <span className="eyebrow">NEEDS CLARIFICATION</span>
          <strong>需要你确认后继续</strong>
        </div>
        <span className="pill warn">{questions.length} 个问题</span>
      </div>
      {message.text && <p>{message.text}</p>}
      <ol className="agent-question-list">
        {questions.map((item) => (
          <li key={item.id || item.question}>
            <span>{item.question}</span>
            {Array.isArray(item.options) && item.options.length > 0 && (
              <span className="agent-question-options">
                {item.options.join(" / ")}
              </span>
            )}
          </li>
        ))}
      </ol>
      <p className="agent-proposal-hint">
        直接在下方输入回答；Agent 不会在澄清前编造关系或参数。
      </p>
    </div>
  );
}

function ProcessProposal({ message, onApply }) {
  const spec = message.spec || {};
  const coverage = message.coverage || message.validation?.coverage;
  const structureValid = isStructureValid(message.validation);
  const coverageComplete = isCoverageComplete(
    message.validation,
    coverage,
  );
  const canApply = canApplyProposal(
    message.validation,
    coverage,
    message.applied,
  );
  return (
    <div className="agent-proposal">
      <div className="agent-proposal-head">
        <div>
          <span className="eyebrow">流程草稿</span>
          <strong>{spec.name || "未命名流程"}</strong>
        </div>
        <span
          className={`pill ${structureValid && coverageComplete ? "good" : "bad"}`}
        >
          {structureValid
            ? coverageComplete
              ? "可以应用"
              : "正在完善"
            : "暂不能应用"}
        </span>
      </div>
      {!canApply && !message.applied && <p>流程暂不能应用，请根据助手提示补充必要信息。</p>}
      <div className="agent-proposal-actions">
        <button
          type="button"
          className="button primary compact"
          onClick={() => onApply(message)}
          disabled={!canApply}
        >
          {message.applied ? "已应用到画布" : "应用为画布草稿"}
        </button>
        <span className="agent-proposal-hint">
          流程草稿已生成，应用后可在画布中查看和调整。
        </span>
      </div>
    </div>
  );
}

function ReliabilityProposal({ message, onApply, onSave, busy }) {
  const spec = message.spec || {};
  const nodes = Array.isArray(spec.nodes) ? spec.nodes : [];
  const participants = nodes.filter((node) => node.participates);
  return (
    <div className="agent-proposal">
      <div className="agent-proposal-head">
        <div>
          <span className="eyebrow">RELIABILITY IR PROPOSAL</span>
          <strong>可靠性配置 · {participants.length} 个参与节点</strong>
        </div>
        <span className={`pill ${message.validation?.valid ? "good" : "bad"}`}>
          {message.validation?.valid ? "可应用" : "需修正"}
        </span>
      </div>
      <p className="agent-proposal-meta">
        Process v{spec.process_version ?? "?"} ·{" "}
        {String(spec.process_hash || "").replace(/^sha256:/, "").slice(0, 12) || "无哈希"}
      </p>
      <ValidationLine validation={message.validation} />
      <div className="agent-reliability-table">
        {nodes.map((node) => (
          <div key={node.node_id} className="agent-reliability-row">
            <span>{node.node_id}</span>
            <span>{node.participates ? "参与" : "不参与"}</span>
            <span>
              {!node.participates
                ? "—"
                : node.distribution === "weibull"
                  ? `Weibull β=${node.beta ?? "缺少"} η=${node.eta ?? "缺少"}`
                  : `指数 λ=${node.lambda ?? "缺少"}`}
            </span>
          </div>
        ))}
      </div>
      <div className="agent-proposal-actions">
        <button
          type="button"
          className="button primary compact"
          onClick={() => onApply(message)}
          disabled={!!message.applied || message.validation?.valid !== true}
        >
          {message.applied ? "已应用到可靠性面板" : "应用到可靠性面板"}
        </button>
        <button
          type="button"
          className="button compact"
          onClick={() => onSave(message)}
          disabled={busy || !!message.saved || message.validation?.valid !== true}
        >
          {message.saved ? "可靠性配置已保存" : "确认并保存全部可靠性配置"}
        </button>
      </div>
      {message.saveError && <p className="form-error">{message.saveError}</p>}
    </div>
  );
}

function ToolMessage({ message }) {
  const running = message.status === "running";
  return (
    <div className={`agent-tool ${running ? "running" : message.status}`}>
      <span className={`agent-tool-dot ${running ? "running" : message.status}`} />
      <div>
        <strong>{toolLabel(message.toolName)}</strong>
        <span>
          {running
            ? "执行中"
            : message.status === "error"
              ? "执行失败"
              : "已完成"}
          {message.summary?.process_name
            ? ` · ${message.summary.process_name}`
            : ""}
          {message.summary?.node_count != null
            ? ` · ${message.summary.node_count} 节点`
            : ""}
          {message.summary?.result_id
            ? ` · ${message.summary.result_id}`
            : ""}
          {message.summary?.process_version != null
            ? ` · v${message.summary.process_version}`
            : ""}
          {typeof message.summary?.overall_reliability === "number"
            ? ` · 整体可靠度 ${(message.summary.overall_reliability * 100).toFixed(2)}%`
            : ""}
          {typeof message.summary?.end_availability === "number"
            ? ` · 完好率 ${(message.summary.end_availability * 100).toFixed(2)}%`
            : ""}
        </span>
      </div>
    </div>
  );
}

export default function AgentPanel({
  messages,
  busy,
  onSend,
  processes,
  activeProcessId,
  onOpenProcess,
  onNewProcess,
  onImport,
  agentStatus,
  currentTool,
  onCancel,
  onApplyProcessProposal,
  onApplyReliabilityProposal,
  onSaveReliabilityProposal,
  reliabilityBusy,
  onCollapsedChange,
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [input, setInput] = useState("");
  const [mermaidFile, setMermaidFile] = useState(null);
  const [fileError, setFileError] = useState("");
  const scrollRef = useRef(null);
  const textareaRef = useRef(null);
  const fileInputRef = useRef(null);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages]);

  const submit = () => {
    const text = input.trim();
    if ((!text && !mermaidFile) || busy) return;
    setInput("");
    const attachment = mermaidFile;
    setMermaidFile(null);
    setFileError("");
    onSend({ text, mermaidFile: attachment });
  };

  const selectMermaidFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const name = file.name || "未命名 Mermaid 文件";
    const allowed = /\.(mmd|mermaid|txt)$/i.test(name) || file.type === "text/plain";
    if (!allowed) {
      setFileError("仅支持 Mermaid 纯文本文件：.mmd、.mermaid 或 .txt。");
      return;
    }
    if (file.size > MAX_MERMAID_BYTES) {
      setFileError(`文件过大：最多 ${(MAX_MERMAID_BYTES / 1024).toLocaleString()} KB。`);
      return;
    }
    setMermaidFile({ name, file });
    setFileError("");
  };

  const insertTemplate = () => {
    setInput(FLOW_REQUIREMENT_TEMPLATE);
    window.requestAnimationFrame(() => {
      const element = textareaRef.current;
      if (!element) return;
      element.focus();
      element.setSelectionRange(element.value.length, element.value.length);
    });
  };

  const statusText = STATUS_LABELS[agentStatus] || agentStatus || "未连接";

  return (
    <aside className={`agent-panel ${collapsed ? "is-collapsed" : ""}`}>
      <div className="agent-header">
        <div className="agent-identity">
          <div className="agent-avatar">AI</div>
          <div>
            <strong>流程建模 Agent</strong>
            <span>
              <i className={`live-dot ${agentStatus === "error" ? "bad" : ""}`} />
              {statusText}
              {currentTool ? ` · ${toolLabel(currentTool)}` : ""}
            </span>
          </div>
        </div>
        <div className="agent-header-actions">
          {busy && onCancel && (
            <button type="button" className="button compact danger" onClick={onCancel}>
              取消执行
            </button>
          )}
          <button
            type="button"
            className="button compact agent-toggle"
            aria-expanded={!collapsed}
            aria-label={collapsed ? "展开 Agent 对话" : "折叠 Agent 对话"}
            onClick={() =>
              setCollapsed((value) => {
                const next = !value;
                onCollapsedChange?.(next);
                return next;
              })
            }
          >
            {collapsed ? "展开" : "折叠"}
          </button>
        </div>
      </div>

      {!collapsed && <>
      <div className="chat-scroll" ref={scrollRef}>
        {messages.map((message, index) => {
          const key = message.id || `${message.role}-${index}`;
          if (message.role === "tool") {
            return (
              <div key={key} className="chat-message tool">
                <ToolMessage message={message} />
              </div>
            );
          }
          if (message.role === "error") {
            return (
              <div key={key} className="chat-message error">
                <div className="chat-role">错误</div>
                <div className="chat-bubble">{message.text}</div>
              </div>
            );
          }
          if (message.role === "analysis") {
            return null;
          }
          if (message.role === "clarification") {
            return (
              <div key={key} className="chat-message clarification">
                <ClarificationMessage message={message} />
              </div>
            );
          }
          if (message.role === "proposal" && message.kind === "process_ir") {
            return (
              <div key={key} className="chat-message proposal">
                <ProcessProposal
                  message={message}
                  onApply={onApplyProcessProposal}
                />
              </div>
            );
          }
          if (message.role === "proposal" && message.kind === "reliability_ir") {
            return (
              <div key={key} className="chat-message proposal">
                <ReliabilityProposal
                  message={message}
                  onApply={onApplyReliabilityProposal}
                  onSave={onSaveReliabilityProposal}
                  busy={reliabilityBusy}
                />
              </div>
            );
          }
          return (
            <div key={key} className={`chat-message ${message.role}`}>
              <div className="chat-role">
                {message.role === "assistant" ? "Agent" : "你"}
              </div>
              <div className={`chat-bubble ${message.streaming ? "streaming" : ""}`}>
                <AgentMessageContent
                  text={message.text}
                  streaming={message.streaming}
                />
                {message.streaming && <span className="streaming-cursor" />}
              </div>
            </div>
          );
        })}
        {busy && (
          <div className="chat-message assistant">
            <div className="chat-role">Agent</div>
            <div className="chat-bubble thinking">
              <span className="thinking-dot" />
              <span className="thinking-dot" />
              <span className="thinking-dot" />
              {currentTool ? ` 正在执行 ${toolLabel(currentTool)}` : " 正在思考"}
            </div>
          </div>
        )}
      </div>

      <div className="quick-commands">
        {QUICK_COMMANDS.map((command) => (
          <button
            key={command}
            type="button"
            className="quick-chip"
            onClick={() => onSend(command)}
            disabled={busy}
          >
            {command}
          </button>
        ))}
      </div>

      <div className="composer">
        <textarea
          ref={textareaRef}
          value={input}
          placeholder={PLACEHOLDER}
          rows={4}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              submit();
            }
          }}
        />
        <input
          ref={fileInputRef}
          type="file"
          accept={MERMAID_FILE_TYPES}
          className="visually-hidden"
          onChange={selectMermaidFile}
        />
        {mermaidFile && (
          <div className="agent-file-chip">
            <span title={mermaidFile.name}>Mermaid · {mermaidFile.name}</span>
            <button
              type="button"
              onClick={() => setMermaidFile(null)}
              disabled={busy}
              aria-label="移除 Mermaid 文件"
            >
              ×
            </button>
          </div>
        )}
        {fileError && <p className="agent-file-error">{fileError}</p>}
        <div className="composer-footer">
          <div className="composer-hints">
            <span>Enter 发送，Shift+Enter 换行</span>
            <span>可附加 Mermaid 纯文本（.mmd / .mermaid / .txt）</span>
          </div>
          <div className="composer-actions">
            <button
              type="button"
              className="button compact"
              onClick={() => fileInputRef.current?.click()}
              disabled={busy}
            >
              附加 Mermaid
            </button>
            <button
              type="button"
              className="button compact template-trigger"
              onClick={insertTemplate}
              disabled={busy}
            >
              使用模板
            </button>
            <button
              type="button"
              className="button primary compact"
              onClick={submit}
              disabled={busy || (!input.trim() && !mermaidFile)}
            >
              发送
            </button>
          </div>
        </div>
      </div>
      </>}

    </aside>
  );
}
