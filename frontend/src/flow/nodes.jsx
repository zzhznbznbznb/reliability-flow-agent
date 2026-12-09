import { Handle, Position } from "@xyflow/react";

const UNIT_LABELS = {
  hour: "小时",
  day: "天",
  month: "月",
  year: "年",
};

function hasValue(value) {
  return value !== null && value !== undefined && value !== "";
}

function formatNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return String(value);
  return Number(number.toFixed(4)).toString();
}

function FlowCount({ count }) {
  if (!count) return null;
  const incoming = Number(count.in) || 0;
  const outgoing = Number(count.out) || 0;
  return (
    <span className="flow-count" title={`进 ${incoming} · 出 ${outgoing}`}>
      进 {incoming} · 出 {outgoing}
    </span>
  );
}

export function BusinessNode({ data, selected }) {
  const node = data.node;
  const unit = UNIT_LABELS[data.unit] || "天";
  const inner = Boolean(data.inner);
  const terminal = node.type === "start" || node.type === "end";
  const metaParts = [];

  if (node.type === "task") {
    if (hasValue(node.duration)) {
      metaParts.push(`${formatNumber(node.duration)}${unit}`);
    }
    if (data.hasLambda && hasValue(data.lambdaValue)) {
      metaParts.push(`λ=${formatNumber(data.lambdaValue)}`);
    }
    if (data.isTestModule && hasValue(data.detectionRate)) {
      metaParts.push(`Ft=${formatNumber(data.detectionRate)}`);
    }
  }

  return (
    <div
      className={`biz-node biz-${node.type} ${selected ? "is-selected" : ""} ${
        inner ? "is-inner" : ""
      } ${terminal ? "is-terminal" : ""}`}
      title={node.description || node.name}
    >
      {node.type !== "start" && (
        <Handle
          id="in"
          type="target"
          position={Position.Top}
          className="biz-handle"
        />
      )}
      <div className="biz-node-title">{node.name}</div>
      <FlowCount count={data.replayCount} />
      {metaParts.length > 0 && (
        <div className="biz-node-meta">{metaParts.join(" · ")}</div>
      )}
      {node.type !== "end" && (
        <Handle
          id="out"
          type="source"
          position={Position.Bottom}
          className="biz-handle"
        />
      )}
    </div>
  );
}

export function SubprocessNode({ data, selected }) {
  const node = data.node;
  const preview = data.preview || {};
  const previewNodes = preview.previewNodes || [];
  return (
    <div
      className={`subprocess-node ${selected ? "is-selected" : ""} ${
        data.expanded ? "is-expanded" : "is-collapsed"
      }`}
    >
      <Handle
        id="in"
        type="target"
        position={Position.Top}
        className="biz-handle subprocess-handle"
      />
      <div className="subprocess-header">
        <strong>{node.name}</strong>
        <FlowCount count={data.replayCount} />
        {data.hasLambda && data.lambdaValue !== null && (
          <span className="subprocess-lambda-chip">
            λ={formatNumber(data.lambdaValue)}
          </span>
        )}
        <div className="subprocess-header-actions">
          <button
            type="button"
            className={`subprocess-param-button ${
              data.hasLambda ? "configured" : "missing"
            }`}
            title="设置阶段故障率 λ"
            onClick={(event) => {
              event.stopPropagation();
              data.onEditParameters?.();
            }}
          >
            λ 参数
          </button>
          <button
            type="button"
            className="subprocess-toggle"
            onClick={(event) => {
              event.stopPropagation();
              data.onToggle?.();
            }}
          >
            {data.expanded ? "收起" : "展开"}
          </button>
        </div>
      </div>
      {!data.expanded && (
        <div className="subprocess-preview">
          {previewNodes.length === 0 && (
            <span className="subprocess-empty">暂无内部节点</span>
          )}
          {previewNodes.map((child) => (
            <span key={child.id} className={`preview-chip preview-${child.type}`}>
              {child.name}
            </span>
          ))}
          {(preview.directCount || 0) > previewNodes.length && (
            <span className="preview-more">
              +{(preview.directCount || 0) - previewNodes.length}
            </span>
          )}
        </div>
      )}
      <Handle
        id="out"
        type="source"
        position={Position.Bottom}
        className="biz-handle subprocess-handle"
      />
    </div>
  );
}

export const nodeTypes = {
  start: BusinessNode,
  task: BusinessNode,
  decision: BusinessNode,
  end: BusinessNode,
  subprocess: SubprocessNode,
};
