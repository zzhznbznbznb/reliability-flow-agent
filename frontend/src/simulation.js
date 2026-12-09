import { unitLabel } from "./project.js";

export const DEFAULT_RELIABILITY_STEP = "1";
export const DEFAULT_RELIABILITY_STEP_UNIT = "day";

export function optimizationStageParameters(catalog) {
  const items = (catalog || []).filter((item) => ["stage_lambda", "stage_weibull_beta", "stage_weibull_eta"].includes(item.parameter_type));
  const groups = new Map();
  for (const item of items) {
    if (!groups.has(item.node_id)) groups.set(item.node_id, []);
    groups.get(item.node_id).push(item);
  }
  const labels = [...groups.values()].map((group) => `${group[0].node_id} ${group[0].node_name}`.toLowerCase());
  const ready = groups.size === 2 && labels.some((label) => label.includes("storage") || label.includes("贮存")) && labels.some((label) => label.includes("duty") || label.includes("值班")) && [...groups.values()].every((group) => {
    const types = new Set(group.map((item) => item.parameter_type));
    const complete = (types.size === 1 && types.has("stage_lambda")) || (types.size === 2 && types.has("stage_weibull_beta") && types.has("stage_weibull_eta"));
    return complete && group.every((item) => item.optimizable && item.current_value != null && Number(item.current_value) > 0);
  });
  return { items, ready };
}

export const TARGET_STATUS_LABELS = {
  achieved: "已达成",
  not_achieved: "未达成",
  unevaluable: "无法评价",
  not_configured: "未设置",
};

export const TARGET_METRIC_LABELS = {
  overall_reliability: "装备使用可靠度",
  end_availability: "装备完好率",
  readiness: "历史时间完好度",
};

export function formatPercent(value, digits = 4) {
  if (value === null || value === undefined || value === "") return "N/A";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return "N/A";
  return `${(numeric * 100).toFixed(digits)}%`;
}

export function formatNumber(value, digits = 6) {
  if (value === null || value === undefined || value === "") return "N/A";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return "N/A";
  return numeric.toFixed(digits);
}

// Expand scientific notation without rounding away small nonzero rates.
export function formatFaultRate(value) {
  if (value === null || value === undefined || value === "") return "N/A";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return "N/A";
  const text = String(numeric);
  if (!/[eE]/.test(text)) return text;
  const [coefficient, exponentText] = text.toLowerCase().split("e");
  const sign = coefficient.startsWith("-") ? "-" : "";
  const unsigned = sign ? coefficient.slice(1) : coefficient;
  const parts = unsigned.split(".");
  const digits = parts.join("");
  const decimalPosition = parts[0].length + Number(exponentText);
  if (decimalPosition <= 0) {
    return `${sign}0.${"0".repeat(-decimalPosition)}${digits}`;
  }
  if (decimalPosition >= digits.length) {
    return `${sign}${digits}${"0".repeat(decimalPosition - digits.length)}`;
  }
  return `${sign}${digits.slice(0, decimalPosition)}.${digits.slice(decimalPosition)}`;
}

export function formatReliabilityStep(
  step,
  stepUnit,
  effectiveStep,
  simulationUnit,
) {
  if (step === null || step === undefined || step === "") {
    return "未记录";
  }
  const sourceUnit = stepUnit || simulationUnit;
  const base = `${formatNumber(step, 6)} ${unitLabel(sourceUnit)}`;
  if (
    effectiveStep !== null &&
    effectiveStep !== undefined &&
    stepUnit &&
    stepUnit !== simulationUnit
  ) {
    return `${base}（换算为 ${formatNumber(
      effectiveStep,
      6,
    )} ${unitLabel(simulationUnit)}）`;
  }
  return base;
}

export function targetStatusLabel(status) {
  return TARGET_STATUS_LABELS[status] || status || "未知";
}

export function targetMetricLabel(metric) {
  return TARGET_METRIC_LABELS[metric] || metric;
}

export function targetStatusTone(status) {
  if (status === "achieved") return "good";
  if (status === "not_achieved") return "bad";
  if (status === "unevaluable") return "warn";
  return "";
}

export function formatSimulationError(error) {
  const payload = error?.payload;
  if (Array.isArray(payload?.issues) && payload.issues.length) {
    return payload.issues.map((issue) => issue.message).join("；");
  }
  const detail = payload?.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    if (Array.isArray(detail.issues) && detail.issues.length) {
      return detail.issues.map((issue) => issue.message).join("；");
    }
    if (typeof detail.message === "string") {
      const nodeLabel = detail.node_name || detail.node_id;
      const suffix =
        nodeLabel && !detail.message.includes(nodeLabel)
          ? `（涉及节点：${nodeLabel}）`
          : "";
      const base = detail.error
        ? `${detail.message}：${detail.error}`
        : detail.message;
      return `${base}${suffix}`;
    }
  }
  return error?.message || "仿真运行失败";
}

export function parseOptionalTarget(rawValue, label) {
  const text = String(rawValue ?? "").trim();
  if (!text) return { value: null, error: "" };
  const value = Number(text);
  if (!Number.isFinite(value)) {
    return { value: null, error: `${label}必须是数字` };
  }
  if (value < 0 || value > 1) {
    return { value: null, error: `${label}必须在 0 到 1 之间` };
  }
  return { value, error: "" };
}

export function buildTargetsFromProject(project) {
  if (!project) return null;
  const reliability = parseOptionalTarget(
    project.reliability_target,
    "装备使用可靠度目标",
  );
  const readiness = parseOptionalTarget(
    project.readiness_target,
    "装备完好率目标",
  );
  if (reliability.error || readiness.error) return null;
  return {
    overall_reliability_min: reliability.value,
    end_availability_min: readiness.value,
  };
}

export function buildEvaluationTargets(overallRaw, endRaw) {
  const overall = parseOptionalTarget(overallRaw, "整体可靠性目标");
  if (overall.error) return { targets: null, error: overall.error };
  const end = parseOptionalTarget(endRaw, "仿真结束可用性目标");
  if (end.error) return { targets: null, error: end.error };
  if (overall.value === null && end.value === null) {
    return { targets: null, error: "" };
  }
  return {
    targets: {
      overall_reliability_min: overall.value,
      end_availability_min: end.value,
    },
    error: "",
  };
}
