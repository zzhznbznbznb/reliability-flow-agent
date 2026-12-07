import {
  BaseEdge,
  EdgeLabelRenderer,
  getBezierPath,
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
  let path;
  let labelX;
  let labelY;

  if (isBack) {
    const laneX = Math.max(sourceX, targetX) + 84;
    path = `M ${sourceX},${sourceY} C ${laneX},${sourceY + 18} ${laneX},${
      targetY - 18
    } ${targetX},${targetY}`;
    labelX = laneX - 6;
    labelY = (sourceY + targetY) / 2;
  } else {
    [path, labelX, labelY] = getBezierPath({
      sourceX,
      sourceY,
      sourcePosition,
      targetX,
      targetY,
      targetPosition,
    });
  }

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
