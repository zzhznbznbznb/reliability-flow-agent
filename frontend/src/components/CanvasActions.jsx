const ADD_ACTIONS = [
  { type: "task", label: "+ 任务" },
  { type: "decision", label: "+ 判断" },
  { type: "start", label: "+ 开始" },
  { type: "end", label: "+ 结束" },
  { type: "subprocess", label: "+ 嵌套块" },
];

export default function CanvasActions({
  disabled,
  canExport,
  onAddNode,
  onExpandAll,
  onCollapseAll,
  onImport,
  onExport,
}) {
  return (
    <div className="canvas-actions" aria-label="流程编辑操作">
      <span className="canvas-actions-label">流程编辑</span>
      <div className="canvas-actions-group">
        {ADD_ACTIONS.map((action) => (
          <button
            key={action.type}
            type="button"
            className="canvas-action-button"
            onClick={() => onAddNode(action.type)}
            disabled={disabled}
          >
            {action.label}
          </button>
        ))}
      </div>
      <div className="canvas-actions-group">
        <button
          type="button"
          className="canvas-action-button"
          onClick={onExpandAll}
          disabled={disabled}
        >
          展开全部
        </button>
        <button
          type="button"
          className="canvas-action-button"
          onClick={onCollapseAll}
          disabled={disabled}
        >
          收起全部
        </button>
      </div>
      <div className="canvas-actions-group">
        <button
          type="button"
          className="canvas-action-button"
          onClick={onImport}
        >
          导入
        </button>
        <button
          type="button"
          className="canvas-action-button"
          onClick={onExport}
          disabled={!canExport}
        >
          导出
        </button>
      </div>
    </div>
  );
}
