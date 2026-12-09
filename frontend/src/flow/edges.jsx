import {
  BaseEdge,
  EdgeLabelRenderer,
  getSmoothStepPath,
} from "@xyflow/react";

export function BusinessEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  markerEnd,
  style,
  label,
  data,
  selected,
}) {
  const isBack = Boolean(data?.isBack);
  const [path, labelX, labelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
    borderRadius: 10,
    offset: isBack ? 28 : 18,
  });

  const mergedStyle = {
    stroke: data?.color || "#64748b",
    strokeWidth: selected ? 2.8 : 1.7,
    ...style,
  };

  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd} style={mergedStyle} />
      {label && (
        <EdgeLabelRenderer>
          <div
            className={`edge-label ${isBack ? "is-back" : ""} ${
              selected ? "is-selected" : ""
            }`}
            style={{
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            }}
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export const edgeTypes = {
  business: BusinessEdge,
};
