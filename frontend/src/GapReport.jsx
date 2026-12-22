// Forats per professor i per grup d'una proposta (només informa, no mou res).
const toMinutes = (time) => {
  const [h, m] = String(time || "").split(":").map(Number);
  return h * 60 + (m || 0);
};

export function gapsBy(activities, field, { lunch = false, ignore = 0 } = {}) {
  const people = {};
  for (const item of activities || []) {
    if (!item.day || !item.start) continue;
    const start = toMinutes(item.start);
    const end = start + Number(item.duration || 1) * 30; // durada en franges de 30 min
    for (const name of String(item[field] || "").split(",").map((n) => n.trim()).filter(Boolean)) {
      people[name] ??= {};
      (people[name][item.day] ??= []).push([start, end]);
    }
  }
  return Object.entries(people)
    .map(([name, days]) => {
      let total = 0;
      for (const slots of Object.values(days)) {
        slots.sort((a, b) => a[0] - b[0]);
        let busyUntil = slots[0][1];
        let lunchLeft = lunch ? 60 : 0;
        for (const [start, end] of slots.slice(1)) {
          let gap = start - busyUntil;
          if (gap > 0) {
            // Fins a 1 h entre les 12h i les 16h compta com a dinar.
            const midday = Math.min(start, 960) - Math.max(busyUntil, 720);
            const meal = Math.max(0, Math.min(midday, lunchLeft));
            lunchLeft -= meal;
            gap -= meal;
            if (gap > ignore) total += gap;
          }
          busyUntil = Math.max(busyUntil, end);
        }
      }
      return { name, hours: total / 60 };
    })
    .sort((a, b) => b.hours - a.hours || a.name.localeCompare(b.name));
}

function GapList({ title, rows }) {
  const total = rows.reduce((sum, row) => sum + row.hours, 0);
  return (
    <div>
      <strong>{title}: {total} h</strong>
      <ul>
        {rows.filter((row) => row.hours > 0).map((row) => (
          <li key={row.name}>{row.name}: {row.hours} h</li>
        ))}
      </ul>
    </div>
  );
}

export default function GapReport({ activities }) {
  return (
    <details>
      <summary>Forats de la proposta</summary>
      <GapList title="Professors" rows={gapsBy(activities, "teacher", { lunch: true })} />
      <GapList title="Grups" rows={gapsBy(activities, "group", { ignore: 30 })} />
    </details>
  );
}
