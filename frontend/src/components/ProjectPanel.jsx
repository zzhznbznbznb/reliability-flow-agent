import { useState } from "react";
import { PROJECT_FIELDS, SIMULATION_UNITS } from "../project.js";

function shortHash(hash) {
  return hash ? hash.replace(/^sha256:/, "").slice(0, 12) : "未保存";
}

const VALIDATION_TEXT = {
  idle: "未校验",
  checking: "校验中",
  valid: "校验通过",
  invalid: "校验失败",
  error: "校验异常",
};

export default function ProjectPanel({
  project,
  onChange,
  validation,
  processId,
  contentHash,
  validationState,
  versions = [],
  processes = [],
  latestVersion,
  viewingVersion,
  onVersionChange,
  onOpenProcess,
  onNewProcess,
  onLoadCivilianExample,
  onReload,
  onOpenSimulation,
  simulationOpen,
  onSave,
  onRunSimulation,
  onValidateAndRun,
  validating = false,
  busy = false,
  dirty = false,
  simulationRunning = false,
}) {
  const [collapsed, setCollapsed] = useState(false);
  const historical = Boolean(
    processId && viewingVersion && viewingVersion !== latestVersion,
  );
  const processValid = validationState === "valid";
  const processBad =
    validationState === "invalid" || validationState === "error";

  const renderField = (field) => {
    const value = project[field.key] ?? "";
    const error = validation.fieldErrors[field.key];
    const common = {
      id: `project-${field.key}`,
      value,
      "aria-invalid": Boolean(error),
      onChange: (event) => onChange(field.key, event.target.value),
    };
    return (
      <div
        className={`field project-field project-${field.kind} project-key-${field.key} ${
          error ? "has-error" : ""
        }`}
        key={field.key}
        title={error || undefined}
      >
        <label htmlFor={`project-${field.key}`}>
          {field.required && <span className="required-mark">*</span>}
          {field.label}
        </label>
        {field.kind === "textarea" ? (
          <textarea rows={2} placeholder={field.placeholder} {...common} />
        ) : field.kind === "select" ? (
          <select {...common}>
            {SIMULATION_UNITS.map((unitOption) => (
              <option key={unitOption.value} value={unitOption.value}>
                {unitOption.label}
              </option>
            ))}
          </select>
        ) : (
          <input
            type={field.kind === "number" ? "number" : "text"}
            min={field.min}
            max={field.max}
            step={field.step}
            placeholder={field.placeholder}
            {...common}
          />
        )}
      </div>
    );
  };

  return (
    <section className={`project-panel ${collapsed ? "is-collapsed" : ""}`}>
      <div className="project-head">
        <div className="project-head-title">
          <h2>项目基本信息与仿真目标</h2>
        </div>
        <div className="project-head-actions">
          <button
            type="button"
            className="button compact"
            onClick={onNewProcess}
            disabled={busy}
          >
            新建流程图
          </button>
          <button type="button" className="button compact" onClick={onLoadCivilianExample} disabled={busy}>
            加载民用设备示例
          </button>
          <button
            type="button"
            className="button compact"
            onClick={onValidateAndRun}
            disabled={validating || busy || simulationRunning}
            title="先检查流程结构和仿真数据；数据完整后执行一次仿真"
          >
            {simulationRunning
              ? "仿真运行中…"
              : validating
                ? "校验中…"
                : "校验并试运行"}
          </button>
          <button
            type="button"
            className="button compact"
            onClick={onSave}
            disabled={busy}
          >
            {dirty ? "保存新版本 *" : "保存新版本"}
          </button>
          <button
            type="button"
            className={`button compact ${simulationOpen ? "primary" : ""}`}
            onClick={onOpenSimulation}
            disabled={busy}
            title={
              validation.valid
                ? "打开仿真运行面板"
                : "打开仿真运行面板，项目参数仍可继续修正"
            }
          >
            {simulationOpen ? "仿真面板已打开" : "仿真面板"}
          </button>
          <button
            type="button"
            className="button compact project-toggle"
            aria-expanded={!collapsed}
            aria-label={collapsed ? "展开项目基本信息与仿真目标" : "折叠项目基本信息与仿真目标"}
            onClick={() => setCollapsed((value) => !value)}
          >
            {collapsed ? "展开" : "折叠"}
          </button>
        </div>
      </div>

      {!collapsed && <div className="project-panel-body">
      <div className="project-process-switcher">
        <div className="field">
          <label htmlFor="active-process">当前流程</label>
          <select
            id="active-process"
            value={processId || ""}
            onChange={(event) => {
              const nextId = event.target.value;
              if (nextId && onOpenProcess) onOpenProcess(nextId);
            }}
            disabled={busy || processes.length === 0}
          >
            {!processId && <option value="">未保存的新流程</option>}
            {processes.map((item) => (
              <option key={item.process_id} value={item.process_id}>
                {item.name || item.process_id} · v{item.latest_version}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="project-grid project-grid-all">
        {PROJECT_FIELDS.map(renderField)}
      </div>
      </div>}
    </section>
  );
}
