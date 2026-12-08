import { useEffect, useState } from "react";

import {
  formatNumber,
  formatPercent,
  formatSimulationError,
  targetMetricLabel,
  targetStatusLabel,
  targetStatusTone,
} from "../simulation";
import { unitLabel } from "../project.js";

const CURRENT_RUNTIME_SEMANTIC_VERSION = "stepwise-cumulative/2.0";

const PHASE_LABELS = {
  idle: "未运行",
  preparing: "准备中",
  running: "运行中",
  success: "运行成功",
  error: "运行失败",
};

function MetricCard({ label, value, note, tone }) {
  return (
    <div className={`metric-card ${tone || ""}`}>
      <span className="metric-label">{label}</span>
      <strong className="metric-value">{value}</strong>
      {note && <span className="metric-note">{note}</span>}
    </div>
  );
}

function TargetTable({ evaluation }) {
  return (
    <div className="result-section">
      <div className="section-heading">
        <h3>目标达成</h3>
        <span className={`pill ${targetStatusTone(evaluation.target_status)}`}>
          {targetStatusLabel(evaluation.target_status)}
        </span>
      </div>
      <div className="table-scroll">
        <table className="result-table">
          <thead>
            <tr>
              <th>指标</th>
              <th>实际值</th>
              <th>目标值</th>
              <th>差距</th>
              <th>状态</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            {evaluation.targets.map((target) => (
              <tr key={target.metric}>
                <td>{targetMetricLabel(target.metric)}</td>
                <td>{formatPercent(target.actual, 4)}</td>
                <td>
                  {target.target === null
                    ? "未设置"
                    : formatPercent(target.target, 4)}
                </td>
                <td>{formatPercent(target.gap, 4)}</td>
                <td>
                  <span className={`pill ${targetStatusTone(target.status)}`}>
                    {targetStatusLabel(target.status)}
                  </span>
                </td>
                <td>{target.reason || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function NodeTable({ nodes, unit }) {
  const lambdaLabels = {
    per_hour: `次/${unitLabel("hour")}`,
    per_day: `次/${unitLabel("day")}`,
    per_month: `次/${unitLabel("month")}`,
    per_year: `次/${unitLabel("year")}`,
  };
  const parameterLabel = (node) => {
    if (node.distribution === "weibull") {
      return `Weibull β=${formatNumber(node.beta, 4)} · η=${formatNumber(
        node.eta,
        4,
      )} ${unit}`;
    }
    return `指数 λ=${node.lambda ?? "—"} ${
      lambdaLabels[node.lambda_unit] || node.lambda_unit || ""
    }`;
  };
  return (
    <div className="result-section">
      <div className="section-heading">
        <h3>可靠性节点 / 阶段指标</h3>
        <span className="section-note">实际统计与理论指标分离</span>
      </div>
      <p className="help">
        指数分布按累计暴露故障概率 P_fail(t)=1-exp(-λ×t) 抽样，Weibull 按
        P_fail(t)=1-exp(-((t/η)^β)) 抽样。t 是贮存和值班共享的累计暴露时间；
        累计越久当步故障概率越高，维修完成后才清零。
      </p>
      {nodes.length === 0 ? (
        <p className="issues-empty">没有参与可靠性计算的节点。</p>
      ) : (
        <div className="table-scroll">
          <table className="result-table">
            <thead>
              <tr>
                <th>节点</th>
                <th>类型</th>
                <th>阶段主任务</th>
                <th>分布参数</th>
                <th>访问</th>
                <th>抽样</th>
                <th>故障</th>
                <th>实际故障频率</th>
                <th>设备平均理论可靠度</th>
              </tr>
            </thead>
            <tbody>
              {nodes.map((node) => (
                <tr key={node.node_id}>
                  <td>
                    <strong>{node.node_name}</strong>
                    <div className="table-subtext">{node.node_id}</div>
                  </td>
                  <td>
                    {node.module_type === "stage" ? "阶段" : "活动"}
                    {Array.isArray(node.scope_path) && node.scope_path.length > 0
                      ? ` · ${node.scope_path.join(" / ")}`
                      : ""}
                  </td>
                  <td>{node.stage_task_id || "—"}</td>
                  <td>{parameterLabel(node)}</td>
                  <td>{node.visit_count}</td>
                  <td>{node.sample_count}</td>
                  <td>{node.failure_count}</td>
                  <td>{formatPercent(node.empirical_failure_frequency, 4)}</td>
                  <td>{formatNumber(node.mean_entity_theoretical_reliability, 6)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="help">
        仿真单位：{unit}；阶段分布参数已按仿真单位换算。指数与 Weibull 共用同一阶段累计年龄。
      </p>
    </div>
  );
}

function TestTable({ tests }) {
  if (!tests || tests.length === 0) {
    return null;
  }
  return (
    <div className="result-section">
      <div className="section-heading">
        <h3>测试模块 / 故障检测</h3>
        <span className="section-note">每个测试阶段只随机抽取一次 pt</span>
      </div>
      <div className="table-scroll">
        <table className="result-table">
          <thead>
            <tr>
              <th>测试节点</th>
              <th>Ft</th>
              <th>测试次数</th>
              <th>有故障次数</th>
              <th>发现故障</th>
              <th>未发现故障</th>
              <th>发现频率</th>
              <th>测试时间</th>
            </tr>
          </thead>
          <tbody>
            {tests.map((test) => (
              <tr key={test.node_id}>
                <td>
                  <strong>{test.node_name}</strong>
                  <div className="table-subtext">{test.node_id}</div>
                </td>
                <td>{test.detection_rate}</td>
                <td>{test.test_count}</td>
                <td>{test.had_fault_count}</td>
                <td>{test.detected_count}</td>
                <td>{test.undetected_count}</td>
                <td>{formatPercent(test.detection_frequency, 4)}</td>
                <td>{test.test_time ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const END_STATE_LABELS = {
  good: "正常结束",
  bad: "异常结束",
  unknown: "未知",
  ongoing: "持续运行中",
};

function EntityTable({ entities }) {
  return (
    <details className="result-section entity-section">
      <summary className="section-heading entity-summary">
        <h3>设备级指标</h3>
        <span className="section-note">{entities.length} 台设备（点击展开）</span>
      </summary>
      {entities.length === 0 ? (
        <p className="issues-empty">没有设备级结果。</p>
      ) : (
        <div className="table-scroll">
          <table className="result-table">
            <thead>
              <tr>
                <th>设备</th>
                <th>最终节点</th>
                <th>结束分类</th>
                <th>结束状态</th>
                <th>故障</th>
                <th>维修</th>
                <th>可用时间</th>
                <th>不可用时间</th>
                <th>当前故障</th>
                <th>完成</th>
                <th>停止原因</th>
              </tr>
            </thead>
            <tbody>
              {entities.map((entity) => (
                <tr key={entity.entity_id}>
                  <td>{entity.entity_id}</td>
                  <td>{entity.final_node_id}</td>
                  <td>
                    {END_STATE_LABELS[entity.end_state_classification] ||
                      entity.end_state_classification}
                  </td>
                  <td>{entity.final_status || "—"}</td>
                  <td>{entity.failure_count}</td>
                  <td>{entity.repair_count}</td>
                  <td>{formatNumber(entity.available_time, 2)}</td>
                  <td>{formatNumber(entity.unavailable_time, 2)}</td>
                  <td>{entity.currently_failed ? "是" : "否"}</td>
                  <td>{entity.completed ? "是" : "否"}</td>
                  <td>{entity.stopped_reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </details>
  );
}

function averageMetric(iterations, key) {
  const values = (iterations || [])
    .map((item) => Number(item?.[key]))
    .filter((value) => Number.isFinite(value));
  if (values.length === 0) return null;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

const PARAMETER_TYPE_LABELS = {
  stage_lambda: "λ",
  stage_weibull_beta: "Weibull β（形状参数）",
  stage_weibull_eta: "Weibull η（尺度参数）",
  detection_rate: "Ft",
  repair_duration: "维修时间",
};

const PARAMETER_UNIT_LABELS = {
  per_hour: "次/小时",
  per_day: "次/天",
  per_month: "次/月",
  per_year: "次/年",
  hour: "小时",
  day: "天",
  month: "月",
  year: "年",
};

const WEIBULL_ETA_UNIT_LABELS = {
  per_hour: "小时",
  per_day: "天",
  per_month: "月",
  per_year: "年",
};

function parameterUnitLabel(parameter) {
  const rawUnit = parameter?.unit;
  if (!rawUnit) return "";
  if (parameter?.parameter_type === "stage_weibull_eta") {
    return WEIBULL_ETA_UNIT_LABELS[rawUnit] || rawUnit;
  }
  return PARAMETER_UNIT_LABELS[rawUnit] || rawUnit;
}

function parameterLabel(parameter) {
  const typeLabel =
    PARAMETER_TYPE_LABELS[parameter?.parameter_type] ||
    parameter?.parameter_type ||
    "参数";
  const unitLabelText = parameterUnitLabel(parameter);
  const unit = unitLabelText ? `（${unitLabelText}）` : "";
  return `${parameter?.node_name || parameter?.node_id || "节点"} · ${typeLabel}${unit}`;
}

const OPTIMIZATION_STOP_REASON_LABELS = {
  targets_met_search_complete: "所有目标达成，且搜索已按精度完成",
  search_budget_exhausted: "搜索预算耗尽，未声明全局最优",
  no_improvement: "连续多轮没有改善",
  no_feasible_solution: "未找到满足目标的参数组合",
  user_cancelled: "用户取消",
  target_achieved: "找到达标方案（旧记录）",
  max_iterations: "达到搜索预算上限（旧记录）",
  no_new_candidate: "没有新的候选组合（旧记录）",
  service_restarted: "服务重启，任务中断",
};

const OPTIMIZATION_PHASE_LABELS = {
  feasibility: "寻找达标方案",
  stage_lambda: "优化故障率 λ",
  stage_weibull_eta: "优化 Weibull η",
  stage_weibull_beta: "优化 Weibull β",
  repair_duration: "优化维修时间",
  detection_rate: "优化检测率 Ft",
  complete: "搜索完成",
};

const OPTIMIZATION_PRIORITY_LABELS = {
  stage_lambda: "1 · 故障率 λ 最大化",
  stage_weibull_eta: "Weibull η 最小化（提高风险暴露）",
  stage_weibull_beta: "Weibull β 按指标裕度择优（非单调）",
  repair_duration: "2 · 维修时间最大化",
  detection_rate: "3 · 检测率 Ft 最小化",
};

function optimizationStopReasonLabel(reason) {
  return (
    OPTIMIZATION_STOP_REASON_LABELS[reason] ||
    reason ||
    "未记录停止原因"
  );
}

function OptimizationSummary({ job, iterations = [] }) {
  if (!job) return null;
  const iterationRows =
    (iterations || []).length > 0
      ? iterations
      : job.iteration_summaries || [];
  const completedCount =
    iterationRows.length || job.completed_iterations || 0;
  const averageReliability = averageMetric(
    iterationRows,
    "overall_reliability",
  );
  const averageReadiness = averageMetric(iterationRows, "readiness");
  const initialById = new Map(
    (job.initial_parameters || []).map((item) => [item.parameter_id, item]),
  );
  const finalParameters =
    (job.final_parameters || []).length > 0
      ? job.final_parameters
      : job.best_parameters || [];
  const rows =
    finalParameters.length > 0
      ? finalParameters
      : job.initial_parameters || [];
  const targets = job.targets || {};
  const targetText = (value) =>
    value === null || value === undefined
      ? "未设置"
      : formatPercent(Number(value), 4);
  const running = ["pending", "running"].includes(job.status);
  const met = job.targets_met === true;
  const pending = job.targets_met === null || job.targets_met === undefined;
  const statusTone = running ? "warn" : met ? "good" : pending ? "warn" : "bad";
  const statusLabel = running
    ? "优化进行中"
    : met
      ? "目标达成"
      : pending
        ? "目标待确认"
        : "目标未达成";

  return (
    <div className="result-section">
      <div className="section-heading">
        <h3>自动优化结论</h3>
        <span className={`pill ${statusTone}`}>{statusLabel}</span>
      </div>
      <div className="metric-grid">
        <div className="metric-card">
          <span className="metric-label">装备使用可靠度</span>
          <strong className="metric-value">
            最优值 {formatPercent(job.best_overall_reliability, 4)}
          </strong>
          <span className="metric-note">
            {completedCount > 0
              ? `${completedCount} 轮平均值：${formatPercent(
                  averageReliability,
                  4,
                )}`
              : "暂无已完成轮次平均值"}
          </span>
          <span className="metric-note">
            目标值：{targetText(targets.overall_reliability_min)}
          </span>
        </div>
        <div className="metric-card">
          <span className="metric-label">战备完好率</span>
          <strong className="metric-value">
            最优值 {formatPercent(job.best_readiness, 4)}
          </strong>
          <span className="metric-note">
            {completedCount > 0
              ? `${completedCount} 轮平均值：${formatPercent(
                  averageReadiness,
                  4,
                )}`
              : "暂无已完成轮次平均值"}
          </span>
          <span className="metric-note">
            目标值：{targetText(targets.readiness_min)}
          </span>
        </div>
      </div>
      <p className="agent-proposal-meta">
        实际仿真 {job.completed_iterations || 0} 轮
        {job.best_iteration ? ` · 最佳轮次第 ${job.best_iteration} 轮` : ""}
        {job.search_phase
          ? ` · 停止阶段：${
              OPTIMIZATION_PHASE_LABELS[job.search_phase] || job.search_phase
            }`
          : ""}
      </p>
      <p className="agent-proposal-meta">
        停止原因：{optimizationStopReasonLabel(job.stop_reason)}
        {job.search_completed
          ? "。搜索已按当前精度完成。"
          : "。这不是全局最优声明。"}
      </p>
      <p className="agent-proposal-meta">
        运行语义：{job.runtime_semantic_version || "旧记录未记录"}
      </p>
      {rows.length > 0 && (
        <div className="table-scroll">
          <table className="result-table">
            <thead>
              <tr>
                <th>参数</th>
                <th>初始值</th>
                <th>最终值</th>
                <th>优化优先级</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((parameter, index) => (
                <tr key={parameter.parameter_id}>
                  <td>{parameterLabel(parameter)}</td>
                  <td>
                    {formatNumber(
                      initialById.get(parameter.parameter_id)?.value,
                      6,
                    )}
                  </td>
                  <td>{formatNumber(parameter.value, 6)}</td>
                  <td>
                    {`${index + 1}. ${
                      OPTIMIZATION_PRIORITY_LABELS[
                        parameter.parameter_type
                      ] || "未设置"
                    }`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function OptimizationIterationTable({ iterations, job, unit }) {
  const rows = iterations || [];
  const definitionSource =
    job?.selected_parameters?.length > 0
      ? job.selected_parameters
      : rows[0]?.parameters || [];
  const columns = definitionSource.map((parameter) => ({
    id: parameter.parameter_id,
    label: parameterLabel(parameter),
  }));
  const rowParameter = (row, parameterId) =>
    (row.parameters || []).find(
      (parameter) => parameter.parameter_id === parameterId,
    );

  return (
    <div className="result-section">
      <div className="section-heading">
        <h3>自动优化逐轮结果</h3>
        <span className="section-note">
          每轮一次仿真 · 仿真单位 {unit}
        </span>
      </div>
      {rows.length === 0 ? (
        <p className="issues-empty">暂无自动优化逐轮结果。</p>
      ) : (
        <div className="table-scroll">
          <table className="result-table">
            <thead>
              <tr>
                <th>迭代轮次</th>
                <th>装备使用可靠度</th>
                <th>战备完好率</th>
                <th>窗口截止状态</th>
                {columns.map((column) => (
                  <th key={column.id}>{column.label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.iteration_index}>
                  <td>第 {row.iteration_index} 轮</td>
                  <td>{formatPercent(row.overall_reliability, 4)}</td>
                  <td>{formatPercent(row.readiness, 4)}</td>
                  <td>
                    {row.window_truncated
                      ? `有 ${row.pending_entity_count || 0} 台未完成 / ${
                          row.open_repair_count || 0
                        } 项维修未完成`
                      : "窗口内无待处理"}
                  </td>
                  {columns.map((column) => (
                    <td key={`${row.iteration_index}-${column.id}`}>
                      {formatNumber(rowParameter(row, column.id)?.value, 6)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function TimePlanSummary({ job, unit }) {
  const plan = job?.time_plan;
  if (!plan) {
    return (
      <div className="result-section">
        <div className="section-heading">
          <h3>自动仿真时间估算</h3>
        </div>
        <p className="issues-empty">
          启动自动优化后，后端会根据当前流程结构自动估算并冻结仿真时间窗口。
        </p>
      </div>
    );
  }
  const planUnit = plan.unit || unit || "day";
  const estimatedDuration =
    plan.estimated_duration ??
    plan.total_duration ??
    job?.simulation_total_time;
  const hasStatus = typeof plan.status === "string";
  const approximate =
    plan.status === "approximate" || plan.approximate === true;
  const statusLabel = !hasStatus
    ? "历史估算记录"
    : approximate
      ? "近似估算"
      : "估算成功";
  const statusTone = !hasStatus ? "" : approximate ? "warn" : "good";
  return (
    <div className="result-section">
      <div className="section-heading">
        <h3>自动仿真时间估算</h3>
        <span className={`pill ${statusTone}`}>{statusLabel}</span>
      </div>
      <div className="metric-grid">
        <MetricCard
          label="自动估算仿真总时间"
          value={`${formatNumber(estimatedDuration, 2)} ${unitLabel(
            planUnit,
          )}`}
          note={`窗口：${formatNumber(plan.simulation_start, 2)} → ${formatNumber(
            plan.simulation_end,
            2,
          )} ${unitLabel(planUnit)}`}
        />
      </div>
    </div>
  );
}

function ResultView({
  result,
  optimizationIterations = [],
  optimizationJob = null,
  unit = "day",
}) {
  const runtimeVersion = result?.simulation?.runtime_semantic_version;
  const legacyRuntime =
    runtimeVersion &&
    runtimeVersion !== CURRENT_RUNTIME_SEMANTIC_VERSION;
  const manualOverall = result?.evaluation?.overall || null;
  const manualUnit = result?.simulation?.simulation_unit || unit;
  const averageReliability = averageMetric(
    optimizationIterations,
    "overall_reliability",
  );
  const averageReadiness = averageMetric(
    optimizationIterations,
    "readiness",
  );
  const hasOptimization = (optimizationIterations || []).length > 0;
  // Optimization rows represent the active automatic result mode. Manual
  // result state is never overwritten; it is simply not used for the cards
  // while automatic optimization results are being displayed.
  const showAverageCards = hasOptimization;
  const showManualCards = Boolean(manualOverall) && !hasOptimization;

  return (
    <div className="simulation-results">
      {legacyRuntime && (
        <p className="help warn-text">
          该实验使用旧运行语义版本 {runtimeVersion}，不可与当前{" "}
          {CURRENT_RUNTIME_SEMANTIC_VERSION} 实验直接比较。
        </p>
      )}
      {showManualCards && (
        <div className="metric-grid">
          <MetricCard
            label="装备使用可靠度（实际）"
            value={formatPercent(manualOverall.overall_reliability, 4)}
            note={`${manualOverall.ever_failed_entity_count}/${manualOverall.entity_count} 台设备曾经故障`}
          />
          <MetricCard
            label="战备完好度（时间口径）"
            value={formatPercent(manualOverall.readiness, 4)}
            note={`可用 ${formatNumber(manualOverall.total_available_time, 2)} / 不可用 ${formatNumber(
              manualOverall.total_unavailable_time,
              2,
            )} ${manualUnit}`}
            tone={
              manualOverall.readiness !== null &&
              manualOverall.readiness >= 0
                ? "good"
                : ""
            }
          />
        </div>
      )}
      {showAverageCards && (
        <div className="metric-grid">
          <MetricCard
            label="平均装备使用可靠度"
            value={formatPercent(averageReliability, 4)}
            note={`基于已完成 ${optimizationIterations.length} 轮优化结果的平均值`}
          />
          <MetricCard
            label="平均战备完好率"
            value={formatPercent(averageReadiness, 4)}
            note={`基于已完成 ${optimizationIterations.length} 轮优化结果的平均值`}
          />
        </div>
      )}
      <OptimizationSummary
        job={optimizationJob}
        iterations={optimizationIterations}
      />
      <OptimizationIterationTable
        iterations={optimizationIterations}
        job={optimizationJob}
        unit={unit}
      />
    </div>
  );
}

function ExperimentHistory({
  experiments,
  loading,
  onRefresh,
  onLoad,
  loadingResultId,
}) {
  const runtimeVersions = new Set(
    (experiments || []).map(
      (item) => item.runtime_semantic_version || "unknown",
    ),
  );
  const mixedRuntimeVersions = runtimeVersions.size > 1;
  return (
    <div className="result-section experiment-history">
      <div className="section-heading">
        <h3>实验历史</h3>
        <button type="button" className="button compact" onClick={onRefresh} disabled={loading}>
          {loading ? "加载中…" : "刷新"}
        </button>
      </div>
      {mixedRuntimeVersions && (
        <p className="help warn-text">
          当前历史中存在不同运行语义版本，指标不可直接横向比较。
        </p>
      )}
      {experiments.length === 0 ? (
        <p className="issues-empty">还没有已保存的实验结果。</p>
      ) : (
        <div className="experiment-list">
          {experiments.map((item) => (
            <button
              type="button"
              key={item.result_id}
              className="experiment-item"
              onClick={() => onLoad(item.result_id)}
              disabled={loadingResultId === item.result_id}
            >
              <span className="experiment-id">{item.result_id}</span>
              <span className="experiment-meta">
                {item.process_name || item.process_id} · v{item.process_version} ·
                Reliability r{item.reliability_revision}
              </span>
              <span className="experiment-meta">
                运行语义：{item.runtime_semantic_version || "旧记录未记录"}
              </span>
              <span className="experiment-meta">
                {new Date(item.created_at).toLocaleString()} · 目标{" "}
                {targetStatusLabel(item.target_status)} · 整体可靠度{" "}
                {formatPercent(item.overall_reliability, 2)}
                {item.simulation_total_time != null ||
                item.simulation_duration != null
                  ? ` · 总时间 ${
                      item.simulation_total_time ?? item.simulation_duration
                    } ${unitLabel(item.simulation_unit || "day")}`
                  : ""}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function SimulationPanel({
  open,
  onClose,
  processId,
  processVersion,
  dirty,
  reliabilityStatus,
  project,
  projectValidation,
  reliabilityReadiness,
  reliabilityDraftDirty = false,
  validationState,
  form,
  onFormChange,
  onProjectChange = null,
  onRun,
  running = false,
  phase = "idle",
  error = "",
  result = null,
  experiments = [],
  experimentLoading = false,
  onListExperiments,
  onLoadExperiment,
  optimizationJob = null,
  optimizationIterations = [],
  optimizationCatalog = [],
  optimizationSelectedIds = [],
  optimizationLoading = false,
  optimizationBusy = false,
  optimizationApplying = false,
  optimizationError = "",
  onToggleOptimizationParameter,
  onStartOptimization,
  onCancelOptimization,
  onApplyOptimization,
}) {
  const unit = unitLabel(project?.simulation_unit || "day");
  const [loadingResultId, setLoadingResultId] = useState(null);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    if (open && onListExperiments) {
      onListExperiments();
    }
  }, [open, onListExperiments]);

  useEffect(() => {
    setLoadError("");
  }, [processId, processVersion]);

  if (!open) return null;

  const updateField = (key, value) => {
    onFormChange?.(key, value);
  };

  const loadResult = async (resultId) => {
    if (!onLoadExperiment) return;
    setLoadError("");
    setLoadingResultId(resultId);
    try {
      await onLoadExperiment(resultId);
    } catch (loadErrorValue) {
      setLoadError(formatSimulationError(loadErrorValue));
    } finally {
      setLoadingResultId(null);
    }
  };

  const projectReady = Boolean(projectValidation?.valid);
  const parametersReady = Boolean(reliabilityReadiness?.ready);
  const canRun =
    Boolean(processId) &&
    !dirty &&
    !reliabilityDraftDirty &&
    reliabilityStatus === "bound" &&
    projectReady &&
    parametersReady &&
    validationState === "valid" &&
    !running;

  const selectedOptimizationParameters = optimizationCatalog.filter(
    (parameter) =>
      optimizationSelectedIds.includes(parameter.parameter_id) &&
      parameter.optimizable &&
      parameter.current_value !== null &&
      parameter.current_value !== undefined,
  );
  const maxIterations = Number(form?.max_iterations);
  const optimizationTargetsFilled =
    String(project?.reliability_target ?? "").trim() !== "" ||
    String(project?.readiness_target ?? "").trim() !== "";
  const optimizationActive = ["pending", "running"].includes(
    optimizationJob?.status,
  );
  const canOptimize =
    Boolean(processId) &&
    !dirty &&
    !reliabilityDraftDirty &&
    reliabilityStatus === "bound" &&
    parametersReady &&
    validationState === "valid" &&
    selectedOptimizationParameters.length > 0 &&
    optimizationTargetsFilled &&
    Number.isInteger(maxIterations) &&
    maxIterations >= 1 &&
    !optimizationLoading &&
    !optimizationBusy &&
    !optimizationActive;
  const canApplyOptimization =
    Boolean(optimizationJob?.best_iteration) &&
    ["completed", "cancelled", "interrupted"].includes(
      optimizationJob?.status,
    ) &&
    !optimizationApplying;
  const targetText = (value) =>
    String(value ?? "").trim() === ""
      ? "未设置"
      : formatPercent(Number(value), 2);

  const readinessHint = !projectReady
    ? projectValidation?.message ||
      "请先补全项目名称、描述、目标值、仿真单位和导弹总数量。"
    : validationState !== "valid"
      ? "流程结构校验未通过，请先修正底部校验问题。"
        : !parametersReady
          ? "仿真参数未就绪，请根据下方提示补齐阶段故障率、检测率、维修/阶段活动持续时间或阶段总时长。"
          : !processId
            ? "请先保存 Process IR 并配置 Reliability IR。"
            : dirty
              ? "流程有未保存修改。请先保存流程，再运行仿真或优化。"
              : reliabilityDraftDirty
                ? "可靠性参数草稿尚未保存。请先点击“保存新版本”，再运行仿真或优化。"
                : reliabilityStatus === "loading"
                ? "正在加载当前版本的可靠性配置…"
                : reliabilityStatus !== "bound"
                  ? "当前 Process IR 版本没有绑定的 Reliability IR，请先保存可靠性配置。"
                  : "使用完整项目参数、当前 Process IR 和 Reliability IR 执行真实仿真，并自动调用 Evaluation。";

  return (
    <section className="simulation-panel" aria-label="仿真运行与结果">
      <div className="simulation-head">
        <div>
          <span className="eyebrow">SIMULATION + EVALUATION</span>
          <h2>仿真运行与结果</h2>
          <p>
            真实 Runtime 执行后自动调用现有 Evaluation，并展示量化评价结果。
          </p>
        </div>
        <div className="simulation-head-actions">
          <span className={`pill simulation-phase ${phase}`}>
            {PHASE_LABELS[phase] || phase}
          </span>
          <button type="button" className="button compact" onClick={onClose}>
            收起
          </button>
        </div>
      </div>

      <div className="simulation-controls">
        <div className="simulation-time-readout">
          <div>
            <span className="eyebrow">OPTIMIZATION ITERATIONS</span>
            <div className="field">
              <label htmlFor="sim-max-iterations">优化执行轮数</label>
              <input
                id="sim-max-iterations"
                type="number"
                min="1"
                step="1"
                value={form?.max_iterations ?? "20"}
                onChange={(event) =>
                  updateField("max_iterations", event.target.value)
                }
                placeholder="例如 20"
              />
            </div>
            <p>
              每轮只运行一次完整仿真；仿真总时长由后端自动时间规划计算并冻结。
            </p>
          </div>
          <span
            className={`pill ${
              Number.isInteger(maxIterations) && maxIterations >= 1
                ? "good"
                : "warn"
            }`}
          >
            {Number.isInteger(maxIterations) && maxIterations >= 1
              ? "轮数已配置"
              : "轮数待填写"}
          </span>
        </div>

        <div className="field-row">
          <div className="field">
            <label htmlFor="sim-seed">随机种子</label>
            <input
              id="sim-seed"
              type="number"
              min="0"
              step="1"
              value={form?.random_seed ?? "2026"}
              onChange={(event) =>
                updateField("random_seed", event.target.value)
              }
            />
          </div>
        </div>

        <div className="result-section">
          <div className="section-heading">
            <h3>自动优化参数</h3>
            <span className="section-note">
              目标：可靠度 {targetText(project?.reliability_target)} · 完好率{" "}
              {targetText(project?.readiness_target)}
            </span>
          </div>
          {optimizationLoading ? (
            <p className="issues-empty">正在读取可优化参数…</p>
          ) : optimizationCatalog.length === 0 ? (
            <p className="issues-empty">
              当前流程没有可优化参数，请先配置阶段 λ、Weibull β/η、检测 Ft
              或维修时长。
            </p>
          ) : (
            <div className="table-scroll">
              <table className="result-table">
                <thead>
                  <tr>
                    <th>选择</th>
                    <th>节点</th>
                    <th>参数</th>
                    <th>当前初始值</th>
                  </tr>
                </thead>
                <tbody>
                  {optimizationCatalog.map((parameter) => (
                    <tr key={parameter.parameter_id}>
                      <td>
                        <input
                          type="checkbox"
                          checked={optimizationSelectedIds.includes(
                            parameter.parameter_id,
                          )}
                          onChange={() =>
                            onToggleOptimizationParameter?.(
                              parameter.parameter_id,
                            )
                          }
                          disabled={!parameter.optimizable}
                        />
                      </td>
                      <td>
                        <strong>{parameter.node_name}</strong>
                        <div className="table-subtext">
                          {parameter.node_id}
                        </div>
                      </td>
                      <td>
                        {PARAMETER_TYPE_LABELS[parameter.parameter_type] ||
                          parameter.parameter_type}
                        {parameterUnitLabel(parameter)
                          ? `（${parameterUnitLabel(parameter)}）`
                          : ""}
                      </td>
                      <td>
                        {parameter.current_value === null ||
                        parameter.current_value === undefined
                          ? "未配置"
                          : formatNumber(parameter.current_value, 6)}
                        {!parameter.optimizable && parameter.reason && (
                          <div className="table-subtext">
                            {parameter.reason}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="help">
            参数初始值来自对应流程块；只优化已勾选且已配置的参数。贮存和
            值班子流程总时长固定，不参与优化。目标请在项目参数区设置。
          </p>
          {optimizationError && (
            <div className="form-error simulation-error">
              {optimizationError}
            </div>
          )}
          <div className="inspector-actions">
            <button
              type="button"
              className="button primary"
              onClick={onStartOptimization}
              disabled={!canOptimize}
            >
              {optimizationBusy
                ? "正在启动…"
                : optimizationActive
                  ? "仿真运行中…"
                  : "运行仿真"}
            </button>
            {optimizationActive && (
              <button
                type="button"
                className="button compact"
                onClick={onCancelOptimization}
              >
                取消优化
              </button>
            )}
            {canApplyOptimization && (
              <button
                type="button"
                className="button compact"
                onClick={onApplyOptimization}
                disabled={optimizationApplying}
              >
                {optimizationApplying ? "应用中…" : "应用最佳参数"}
              </button>
            )}
          </div>
          {optimizationJob && (
            <p className="help">
              优化任务：{optimizationJob.status} · 当前第{" "}
              {optimizationJob.current_iteration} /{" "}
              {optimizationJob.max_iterations} 轮 · 已完成{" "}
              {optimizationJob.completed_iterations} 轮
            </p>
          )}
          <TimePlanSummary job={optimizationJob} unit={unit} />
        </div>

        <p className={`help simulation-hint ${canOptimize ? "" : "warn-text"}`}>
          {canOptimize
            ? "点击“运行仿真”将启动自动参数优化；每轮只运行一次完整仿真。"
            : "请选择至少一个可优化参数、设置至少一个目标，并填写有效的优化执行轮数。"}
        </p>
        {!parametersReady && reliabilityReadiness?.issues?.length > 0 && (
          <ul className="readiness-issues">
            {reliabilityReadiness.issues.map((issue, index) => (
              <li key={`${issue}-${index}`}>{issue}</li>
            ))}
          </ul>
        )}
        {(error || loadError) && (
          <div className="form-error simulation-error">
            {error || loadError}
          </div>
        )}

      </div>

      {!result && optimizationIterations.length === 0 && !optimizationJob ? (
        <div className="simulation-empty">
          <p>运行后，这里会显示两项核心指标和详细数据表格区域。</p>
        </div>
      ) : (
        <ResultView
          result={result}
          optimizationIterations={optimizationIterations}
          optimizationJob={optimizationJob}
          unit={unit}
        />
      )}
    </section>
  );
}
