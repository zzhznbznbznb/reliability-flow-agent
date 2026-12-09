function finiteNumber(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function cloneCounts(counts) {
  return Object.fromEntries(
    Object.entries(counts).map(([nodeId, value]) => [nodeId, { ...value }]),
  );
}

/** Build an in-memory, event-backed replay timeline for one simulation run. */
export function buildSimulationReplay(simulation) {
  if (!simulation || !Array.isArray(simulation.events)) return null;
  const events = simulation.events
    .filter((event) => event && event.node_id && Number.isFinite(Number(event.time)))
    .sort((left, right) =>
      Number(left.time) - Number(right.time) || Number(left.seq || 0) - Number(right.seq || 0),
    );
  if (!events.length) return null;

  const start = finiteNumber(simulation.simulation_start);
  const end = finiteNumber(simulation.simulation_end, start);
  const times = [...new Set([
    start,
    ...events.map((event) => Number(event.time)),
    end,
  ])].sort((left, right) => left - right);
  const counts = {};
  const frames = [];
  let eventIndex = 0;

  for (const time of times) {
    while (eventIndex < events.length && Number(events[eventIndex].time) <= time) {
      const event = events[eventIndex];
      const current = counts[event.node_id] || { in: 0, out: 0 };
      if (event.event_type === "node_entered" || event.event_type === "subprocess_entered") current.in += 1;
      if (event.event_type === "node_completed") current.out += 1;
      counts[event.node_id] = current;
      eventIndex += 1;
    }
    frames.push({
      time,
      eventCount: eventIndex,
      counts: cloneCounts(counts),
    });
  }

  return {
    randomSeed: simulation.random_seed,
    simulationStart: start,
    simulationEnd: end,
    events,
    frames,
  };
}

