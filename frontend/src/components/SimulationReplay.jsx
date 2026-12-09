import { formatNumber } from "../simulation";

export default function SimulationReplay({ replay, index, onIndexChange }) {
  if (!replay || replay.frames.length < 2) return null;
  const frame = replay.frames[index] || replay.frames[0];
  const maxIndex = replay.frames.length - 1;
  return (
    <section className="simulation-replay" aria-label="仿真回放">
      <div className="simulation-replay-heading">
        <strong>仿真回放轨迹</strong>
        <span>
          {frame.finalSnapshot ? `仿真结束 t=${formatNumber(frame.time, 2)}` : `t=${formatNumber(frame.time, 2)} · 事件 ${frame.eventCount}/${replay.events.length}`} · 随机种子 {replay.randomSeed}
        </span>
      </div>
      <input
        className="simulation-replay-range"
        type="range"
        min="0"
        max={maxIndex}
        step="1"
        value={Math.min(index, maxIndex)}
        aria-label="仿真回放轨迹"
        onChange={(event) => onIndexChange(Number(event.target.value))}
      />
      <div className="simulation-replay-scale">
        <span>{formatNumber(replay.simulationStart, 2)}</span>
        <span>{formatNumber(replay.simulationEnd, 2)}</span>
      </div>
      <p className="simulation-replay-help">
        拖动轨迹查看各流程块的累计进/出数量；数据只保留在当前页面内，不写入持久化存储。
      </p>
    </section>
  );
}

