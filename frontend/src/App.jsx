import React, { useEffect, useMemo, useRef, useState } from "react";
import { DataSheetGrid, textColumn, floatColumn, checkboxColumn, keyColumn } from "react-datasheet-grid";
import "react-datasheet-grid/dist/style.css";
import "./App.css";

const API_URL = (
  import.meta.env.VITE_API_URL?.trim()
  || (import.meta.env.DEV ? "http://127.0.0.1:8000" : "")
).replace(/\/+$/, "");

const DAYS = ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres"];
// Ordre fix dels grups a tota l'aplicació; els que no hi són van al final.
const GROUP_ORDER = ["PFI", "1r COM", "2n COM", "1r APGI", "2n APGI", "Comú", "GP", "GI"];
const groupOrderIndex = (name) => {
  const position = GROUP_ORDER.findIndex((item) => item.toLowerCase() === String(name || "").trim().toLowerCase());
  return position === -1 ? GROUP_ORDER.length : position;
};
const compareGroupNames = (first, second) =>
  groupOrderIndex(first) - groupOrderIndex(second) || String(first || "").localeCompare(String(second || ""), "ca");
const sortGroupsByOrder = (list) =>
  Array.isArray(list) ? [...list].sort((first, second) => compareGroupNames(first?.name, second?.name)) : list;
const DAY_ABBR = { Dilluns: "Dl", Dimarts: "Dt", Dimecres: "Dc", Dijous: "Dj", Divendres: "Dv" };
const dayAbbr = (day) => DAY_ABBR[day] || String(day).slice(0, 3);
const DAY_ALIASES = {
  dilluns: "Dilluns",
  dimarts: "Dimarts",
  dimecres: "Dimecres",
  dijous: "Dijous",
  divendres: "Divendres",
  monday: "Dilluns",
  tuesday: "Dimarts",
  wednesday: "Dimecres",
  thursday: "Dijous",
  friday: "Divendres",
};

// Fase 2 (dades acadèmiques com a taula editable): columnes per a la graella
// d'Assignatures, calcades dels camps reals que ja accepta AssignmentDTO al
// backend (POST/PATCH /academic-data/assignments). Cap canvi de model.
const ASSIGNMENT_SHEET_COLUMNS = [
  { ...keyColumn("teacher", textColumn), title: "Professor" },
  { ...keyColumn("subject", textColumn), title: "Assignatura" },
  { ...keyColumn("group", textColumn), title: "Grup" },
  { ...keyColumn("weekly_hours", floatColumn), title: "Hores setmanals" },
  { ...keyColumn("allowed_session_lengths", textColumn), title: "Durades de sessió" },
  { ...keyColumn("preferred_room", textColumn), title: "Aula preferida" },
  { ...keyColumn("max_session_days", textColumn), title: "Màx. dies" },
  { ...keyColumn("fixed_day", textColumn), title: "Dia fix" },
  { ...keyColumn("fixed_start", textColumn), title: "Hora fixa" },
  { ...keyColumn("consecutive_group", textColumn), title: "Consecutiva amb" },
  { ...keyColumn("notes", textColumn), title: "Notes" },
];

const TEACHER_SHEET_COLUMNS = [
  { ...keyColumn("name", textColumn), title: "Nom" },
  { ...keyColumn("active", checkboxColumn), title: "Actiu" },
  { ...keyColumn("dedication_pct", floatColumn), title: "Dedicació (%)" },
  { ...keyColumn("dni", textColumn), title: "DNI" },
  { ...keyColumn("center_hours", floatColumn), title: "Hores de centre" },
  { ...keyColumn("coordination_name", textColumn), title: "Coordinació (nom)" },
  { ...keyColumn("coordination_hours", floatColumn), title: "Coordinació (hores)" },
  { ...keyColumn("max_days", textColumn), title: "Màx. dies" },
  { ...keyColumn("max_attendance_days", textColumn), title: "Màx. dies assistència" },
  { ...keyColumn("split_shift", checkboxColumn), title: "Jornada partida" },
  { ...keyColumn("tutor_of", textColumn), title: "Tutor/a de" },
];

const GROUP_SHEET_COLUMNS = [
  { ...keyColumn("name", textColumn), title: "Nom del grup" },
  { ...keyColumn("tutor", textColumn), title: "Tutor" },
];

const ROOM_SHEET_COLUMNS = [
  { ...keyColumn("name", textColumn), title: "Nom de l'aula" },
  { ...keyColumn("capacity", floatColumn), title: "Capacitat" },
];

// Reunions de coordinació conjuntes (/academic-data/coordination-meetings).
// "participants" s'edita com a text separat per comes.
const COORDINATION_SHEET_COLUMNS = [
  { ...keyColumn("name", textColumn), title: "Nom de la reunió" },
  { ...keyColumn("active", checkboxColumn), title: "Activa" },
  { ...keyColumn("coordinator", textColumn), title: "Coordinador/a" },
  { ...keyColumn("participants", textColumn), title: "Participants (separats per coma)" },
  { ...keyColumn("hours", floatColumn), title: "Durada (h)" },
  { ...keyColumn("preferred_day", textColumn), title: "Dia preferit" },
  { ...keyColumn("window_start", textColumn), title: "Franja des de" },
  { ...keyColumn("window_end", textColumn), title: "Franja fins a" },
  { ...keyColumn("series", textColumn), title: "Nom de sèrie" },
];

const coordinationPayload = (row) => ({
  name: row.name,
  active: row.active !== false,
  coordinator: row.coordinator || "",
  participants: String(row.participants || "").split(/[,;]/).map((item) => item.trim()).filter(Boolean),
  hours: Number(row.hours) > 0 ? Number(row.hours) : 1,
  preferred_day: row.preferred_day || "",
  window_start: row.window_start || "",
  window_end: row.window_end || "",
  series: row.series || "",
});

const HOURS = [
  "8:00",
  "8:30",
  "9:00",
  "9:30",
  "10:00",
  "10:30",
  "11:00",
  "11:30",
  "12:00",
  "12:30",
  "13:00",
  "13:30",
  "14:00",
  "14:30",
  "15:00",
  "15:30",
  "16:00",
  "16:30",
  "17:00",
  "17:30",
  "18:00",
  "18:30",
  "19:00",
  "19:30",
  "20:00",
  "20:30",
  "21:00",
  "21:30",
];

function activityKey(activity) {
  return `${activity.day}-${activity.start}`;
}

function mergeContiguousActivities(activities) {
  const sorted = [...activities].sort((first, second) => {
    const dayDifference = DAYS.indexOf(first.day) - DAYS.indexOf(second.day);
    if (dayDifference !== 0) {
      return dayDifference;
    }
    return HOURS.indexOf(first.start) - HOURS.indexOf(second.start);
  });
  const merged = [];

  sorted.forEach((activity) => {
    const previous = merged[merged.length - 1];
    const sameActivity = previous
      && !previous.isSyntheticBreak
      && !activity.isSyntheticBreak
      && previous.day === activity.day
      && previous.subject === activity.subject
      && previous.teacher === activity.teacher
      && previous.group === activity.group
      && previous.room === activity.room
      && HOURS.indexOf(previous.start) + Number(previous.duration || 1) === HOURS.indexOf(activity.start);

    if (!sameActivity) {
      merged.push({ ...activity, mergedActivityIds: [activity.id] });
      return;
    }

    previous.duration = Number(previous.duration || 1) + Number(activity.duration || 1);
    previous.mergedActivityIds = [...(previous.mergedActivityIds || []), activity.id];
  });

  return merged;
}

function createTeacherRestrictionDraft(teacherName = "") {
  return {
    teacher: teacherName,
    no_gaps: false,
    max_days: "",
    max_hours_per_day: "",
    max_consecutive_hours: "",
    preferred_availability: [],
    unavailable_slots: [],
    weekly_meeting_active: true,
    weekly_coordination_active: true,
  };
}

function createGroupRestrictionDraft(groupName = "") {
  return {
    group: groupName,
    no_gaps: false,
    max_hours_per_day: "",
    max_consecutive_hours: "",
    max_days: "",
    preferred_availability: [],
    unavailable_slots: [],
    daily_start_time: "",
    daily_max_end_time: "",
    daily_windows: {},
    break_days: [],
    break_slots: [],
    locked: false,
  };
}

function parseSlotList(value) {
  return String(value || "")
    .split(/\n|,/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function formatSlotList(slots) {
  return (slots || []).join("\n");
}

function normalizeAvailabilitySlot(slot) {
  const value = String(slot || "").trim();
  if (!value) {
    return "";
  }
  if (value.includes("-")) {
    const [day, ...hourParts] = value.split("-");
    return `${day.trim()}-${hourParts.join("-").trim()}`;
  }
  const parts = value.split(/\s+/);
  if (parts.length < 2) {
    return value;
  }
  return `${parts.slice(0, -1).join(" ")}-${parts[parts.length - 1]}`;
}

function getSlotPosition(slotKey) {
  const [day, hour] = String(slotKey).split("-");
  const dayIndex = DAYS.indexOf(day);
  const hourIndex = HOURS.indexOf(hour);
  if (dayIndex < 0 || hourIndex < 0) {
    return -1;
  }
  return dayIndex * HOURS.length + hourIndex;
}

function getSlotRange(startSlot, endSlot) {
  const start = getSlotPosition(startSlot);
  const end = getSlotPosition(endSlot);
  if (start < 0 || end < 0) {
    return [];
  }

  const startIndex = Math.min(start, end);
  const endIndex = Math.max(start, end);
  const slots = [];
  for (let index = startIndex; index <= endIndex; index += 1) {
    const dayIndex = Math.floor(index / HOURS.length);
    const hourIndex = index % HOURS.length;
    if (dayIndex < DAYS.length && hourIndex < HOURS.length) {
      slots.push(`${DAYS[dayIndex]}-${HOURS[hourIndex]}`);
    }
  }
  return slots;
}

function getAvailabilitySelectionRange(startSlot, endSlot) {
  if (!startSlot || !endSlot) {
    return [];
  }

  const [startDay, startHour] = String(startSlot).split("-");
  const [endDay, endHour] = String(endSlot).split("-");
  const startDayIndex = DAYS.indexOf(startDay);
  const endDayIndex = DAYS.indexOf(endDay);
  const startHourIndex = HOURS.indexOf(startHour);
  const endHourIndex = HOURS.indexOf(endHour);

  if (startDayIndex < 0 || endDayIndex < 0 || startHourIndex < 0 || endHourIndex < 0) {
    return [];
  }

  const minDayIndex = Math.min(startDayIndex, endDayIndex);
  const maxDayIndex = Math.max(startDayIndex, endDayIndex);
  const minHourIndex = Math.min(startHourIndex, endHourIndex);
  const maxHourIndex = Math.max(startHourIndex, endHourIndex);

  const slots = [];
  for (let dayIndex = minDayIndex; dayIndex <= maxDayIndex; dayIndex += 1) {
    for (let hourIndex = minHourIndex; hourIndex <= maxHourIndex; hourIndex += 1) {
      slots.push(`${DAYS[dayIndex]}-${HOURS[hourIndex]}`);
    }
  }

  return slots;
}

function normalizeTimetableActivity(activity) {
  if (!activity) {
    return activity;
  }

  const normalized = { ...activity };
  const dayValue = String(activity.day ?? "");
  const startValue = String(activity.start ?? "");

  const dayMatch = dayValue.match(/day\s*(\d+)/i);
  if (dayMatch) {
    const dayIndex = Number(dayMatch[1]);
    normalized.day = DAYS[dayIndex] ?? dayValue;
  } else {
    normalized.day = DAY_ALIASES[dayValue.trim().toLowerCase()] || dayValue;
  }

  const startMatch = startValue.match(/period\s*(\d+)/i);
  if (startMatch) {
    const startIndex = Number(startMatch[1]);
    normalized.start = HOURS[startIndex] ?? startValue;
  }

  return normalized;
}

function normalizeDayLabel(value) {
  const text = String(value || "").trim().toLowerCase();
  return DAY_ALIASES[text] || String(value || "").trim();
}

function conflictActivityIds(conflicts) {
  return new Set(
    conflicts.flatMap((conflict) => conflict.activities || conflict.data?.activities || [])
  );
}

// Paleta de colors per identificar grups visualment al calendari (espec 01:
// "Cada grup tindrà un color principal... els colors han de servir únicament
// per identificar, no han de ser decoratius"). To muted/minimalista, no
// gradients ni ombres marcades.
const GROUP_COLOR_PALETTE = [
  { background: "#2f6f73", border: "#245b5f" }, // teal (color original, per compatibilitat visual)
  { background: "#3d5a80", border: "#2c4560" }, // blau pissarra
  { background: "#5b5f97", border: "#43466f" }, // lavanda fosc
  { background: "#6a8759", border: "#4f6642" }, // verd oliva
  { background: "#8a5a44", border: "#6b4433" }, // terracota
  { background: "#4a6670", border: "#374d55" }, // blau grisós
  { background: "#7a5c7e", border: "#5c4560" }, // malva
  { background: "#5a7d7c", border: "#436160" }, // verd maragda apagat
  { background: "#6d6875", border: "#514d58" }, // gris violaci
  { background: "#7c6a4d", border: "#5e503a" }, // marró daurat
];

function getGroupColor(groupName) {
  const key = (groupName || "").trim().toLowerCase();
  if (!key) return GROUP_COLOR_PALETTE[0];
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  return GROUP_COLOR_PALETTE[hash % GROUP_COLOR_PALETTE.length];
}

// Fase 4 (cerca instantània): coincidència simple, sense distingir
// majúscules/minúscules, contra qualsevol dels camps rellevants d'una fila.
function matchesSearch(query, fields) {
  if (!query || !query.trim()) return true;
  const q = query.trim().toLowerCase();
  return fields.some((field) => String(field || "").toLowerCase().includes(q));
}

// Fase 4 (ordenar per columna): clicar una capçalera ordena per aquell
// camp; tornar-hi a clicar inverteix la direcció.
function applyAcademicSort(rows, sortState) {
  if (!sortState.key) return rows;
  const sorted = [...rows].sort((a, b) => {
    const va = a[sortState.key];
    const vb = b[sortState.key];
    if (typeof va === "number" || typeof vb === "number") {
      return (parseFloat(va) || 0) - (parseFloat(vb) || 0);
    }
    return String(va || "").localeCompare(String(vb || ""), "ca", { sensitivity: "base" });
  });
  return sortState.direction === "desc" ? sorted.reverse() : sorted;
}

function toggleAcademicSort(key, setSortState) {
  setSortState((prev) => ({
    key,
    direction: prev.key === key && prev.direction === "asc" ? "desc" : "asc",
  }));
}

function sortIndicator(key, sortState) {
  if (sortState.key !== key) return "";
  return sortState.direction === "asc" ? " ▲" : " ▼";
}

function conflictMessagesByActivity(conflicts) {
  const map = new Map();
  for (const conflict of conflicts) {
    const ids = conflict.activities || conflict.data?.activities || [];
    for (const id of ids) {
      const list = map.get(id) || [];
      list.push(conflict.message || conflict.type || "Conflicte no especificat");
      map.set(id, list);
    }
  }
  return map;
}

// El backend encara no envia un camp de severitat explícit a les incidències
// (veure serialize_conflict a scheduler_use_cases.py: type, message, teacher,
// day, start, activities). Mentre no s'afegeixi, es dedueix a partir de
// `conflict.type` amb aquesta classificació. Si en algun moment el backend
// envia `conflict.severity`, es fa servir directament i es respecta.
const INCIDENT_SEVERITY_STYLES = {
  error: {
    label: "Error bloquejant",
    background: "#fdecea",
    border: "#e53935",
    text: "#b71c1c",
  },
  warning: {
    label: "Advertència",
    background: "#fff4e5",
    border: "#fb8c00",
    text: "#8a4b00",
  },
  info: {
    label: "Informació",
    background: "#e8f1fd",
    border: "#1e88e5",
    text: "#0d47a1",
  },
};

function classifyConflictSeverity(conflict) {
  if (conflict.severity && INCIDENT_SEVERITY_STYLES[conflict.severity]) {
    return conflict.severity;
  }
  const type = String(conflict.type || "").toLowerCase();
  if (/(overlap|double|solap|xoc|clash|duplicat|room_conflict|teacher_conflict|group_conflict)/.test(type)) {
    return "error";
  }
  if (/(prefer|soft|advert|warn|gap|consecutiu)/.test(type)) {
    return "warning";
  }
  return "info";
}

function resolveConflictActivities(conflict, allActivities) {
  const ids = conflict.activities || conflict.data?.activities || [];
  return ids
    .map((id) => allActivities.find((activity) => activity.id === id))
    .filter(Boolean);
}

function formatConflictField(values) {
  const unique = Array.from(new Set(values.filter(Boolean)));
  return unique.length > 0 ? unique.join(" / ") : "";
}

function getGroupParentName(groupName) {
  const trimmed = String(groupName || "").trim();
  if (!trimmed) {
    return "";
  }

  const subgroupMatch = trimmed.match(/^(.*?)(?:\s+(?:1Q|2Q))$/i);
  return subgroupMatch ? subgroupMatch[1].trim() : trimmed;
}

// Un camp de grup pot contenir diversos grups separats per coma (p.ex.
// "GI, GP"). Aquesta funció retorna cada grup individual per separat, amb
// el sufix 1Q/2Q ja retirat de cadascun.
function individualGroupNames(groupField) {
  return String(groupField || "")
    .split(",")
    .map((part) => getGroupParentName(part))
    .filter(Boolean);
}

// Retorna cert si l'activitat pertany al grup seleccionat, tant si el seu
// camp de grup és un sol grup com si és una combinació (p.ex. una activitat
// de "GI, GP" pertany tant a "GI" com a "GP" individualment).
function activityBelongsToGroup(groupField, selectedGroup) {
  if (!selectedGroup) {
    return false;
  }
  const target = selectedGroup.trim().toLowerCase();
  return individualGroupNames(groupField).some((name) => name.toLowerCase() === target);
}

// Retorna cert si dos camps de grup comparteixen algun grup individual en
// comú (no cal que siguin idèntics): "GI" i "GI, GP" es consideren el
// mateix grup a efectes de conflicte/agrupació perquè GI és comú a totes
// dues.
function groupsOverlap(groupFieldA, groupFieldB) {
  const namesB = new Set(individualGroupNames(groupFieldB).map((name) => name.toLowerCase()));
  return individualGroupNames(groupFieldA).some((name) => namesB.has(name.toLowerCase()));
}

function isSubgroupGroupName(groupName) {
  return /(?:^|\s)(?:1Q|2Q)$/i.test(String(groupName || "").trim());
}

function isCombinedGroupName(groupName) {
  return individualGroupNames(groupName).length > 1;
}

function getVisibleActivitiesForSlot(slotActivities, selectedGroup) {
  if (!selectedGroup) {
    // Sense grup seleccionat estem en vista de professor: les activitats
    // ja venen filtrades pel professor abans d'arribar aquí, així que no
    // cal (ni es pot) aplicar la lògica de desduplicació per grup pare.
    return slotActivities || [];
  }

  const matchingActivities = (slotActivities || []).filter((activity) => {
    return activityBelongsToGroup(activity?.group, selectedGroup);
  });

  if (!matchingActivities.length) {
    return [];
  }

  const hasFullParentActivity = matchingActivities.some((activity) => (
    activity?.group === selectedGroup && !isCombinedGroupName(activity?.group)
  ));
  if (hasFullParentActivity) {
    return matchingActivities.filter((activity) => (
      activity?.group === selectedGroup || isCombinedGroupName(activity?.group)
    ));
  }

  const visibleActivities = [];
  const seenSubgroups = new Set();

  matchingActivities.forEach((activity) => {
    const subgroupKey = isSubgroupGroupName(activity?.group) ? activity.group : null;
    if (!subgroupKey) {
      return;
    }

    if (seenSubgroups.has(subgroupKey)) {
      return;
    }

    seenSubgroups.add(subgroupKey);
    visibleActivities.push(activity);
  });

  const combinedActivities = matchingActivities.filter((activity) => isCombinedGroupName(activity?.group));
  return [...combinedActivities, ...visibleActivities.filter((activity) => isSubgroupGroupName(activity?.group))];
}

function getQuarterSuffix(value) {
  const text = String(value || "").trim();
  const match = text.match(/(?:\s|^)(1Q|2Q)$/i);
  return match ? match[1].toUpperCase() : null;
}

function getSubjectBaseName(value) {
  const text = String(value || "").trim();
  return text.replace(/(?:\s|^)(1Q|2Q)$/i, "").replace(/\s+/g, " ").trim().toLowerCase();
}

/**
 * La Tutoria no és lectiva per defecte, excepte per al grup PFI. Es compara
 * per paraules senceres perquè també comptin 'PFI Tutoria' o 'Tutoria
 * famílies'; la lectivitat depèn del grup, igual que al backend.
 */
function isTutoriaSubject(subject) {
  const tokens = String(subject || "")
    .trim()
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
  return tokens.some((token) => token === "tutoria" || token === "tutories");
}

function isNonLectiveTutoriaActivity(activity) {
  return isTutoriaSubject(activity?.subject)
    && !activityBelongsToGroup(activity?.group, "PFI");
}

/**
 * Missatges per als errors coneguts de l'assistent de resolució. El backend
 * respon amb un codi (`missing_api_key`, `api_call_failed`, ...) i sovint una
 * explicació a `detail`; per una proposta que ja no existeix, el codi arriba a
 * `detail` (HTTP 404). Mai s'ha de mostrar el codi cru a la persona usuària.
 */
const ASSISTANT_ERROR_MESSAGES = {
  proposal_not_found:
    "La proposta que tenies oberta ja no és al servidor (probablement s'ha reiniciat el backend). Torna-la a generar o accepta l'horari actual.",
  missing_api_key:
    "L'assistent no està configurat: cal definir la variable ANTHROPIC_API_KEY al backend.",
  missing_dependency:
    "L'assistent no està instal·lat al backend (cal el paquet 'anthropic').",
};

const ASSISTANT_GENERIC_ERROR = "No s'ha pogut contactar l'assistent.";

function assistantErrorMessage(data) {
  const payload = data || {};
  const code = payload.error || payload.detail;
  if (ASSISTANT_ERROR_MESSAGES[code]) {
    return ASSISTANT_ERROR_MESSAGES[code];
  }
  // Error del servei d'IA: el detall és el que permet diagnosticar-ho
  // (clau invàlida, model inexistent, sense crèdit...).
  if (payload.error === "api_call_failed" && payload.detail) {
    return `L'assistent ha respost amb un error del servei d'IA: ${payload.detail}`;
  }
  if (typeof payload.detail === "string" && payload.detail && payload.detail !== "proposal_not_found") {
    return payload.detail;
  }
  return ASSISTANT_GENERIC_ERROR;
}

// Selector de professors amb caselles: serveix per posar-ne dos (o més) a la
// mateixa assignatura (es desa com "A, B").
function TeacherMultiPicker({ teachers, value, onChange }) {
  const selected = value ? value.split(",").map((name) => name.trim()).filter(Boolean) : [];
  const knownNames = teachers.map((teacher) => teacher.name);
  const names = [...selected.filter((name) => !knownNames.includes(name)), ...knownNames];
  const toggle = (name) =>
    onChange((selected.includes(name) ? selected.filter((item) => item !== name) : [...selected, name]).join(", "));
  return (
    <details>
      <summary style={{ cursor: "pointer" }}>{selected.length ? selected.join(", ") : "Professor/s"}</summary>
      <div
        style={{
          maxHeight: 190,
          overflowY: "auto",
          padding: 6,
          border: "1px solid #c9d3e0",
          borderRadius: 6,
          background: "white",
        }}
      >
        {names.map((name) => (
          <label key={name} style={{ display: "flex", gap: 6, alignItems: "center", fontSize: "0.85rem" }}>
            <input type="checkbox" checked={selected.includes(name)} onChange={() => toggle(name)} />
            {name}
          </label>
        ))}
      </div>
      <div className="muted" style={{ fontSize: 11 }}>Marca'n més d'un si l'assignatura la fan dos professors</div>
    </details>
  );
}

const isManagementTeam = (teacher) => String(teacher?.coordination_name || "").trim().toLowerCase() === "ed";

async function requestAssistantReply(proposalId, text, history) {
  const response = await fetch(`${API_URL}/assistant/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ proposal_id: proposalId || null, message: text, history }),
  });
  const data = await response.json().catch(() => ({}));
  return { ok: response.ok && data.ok === true, data };
}

async function requestAssistantStatus() {
  try {
    const response = await fetch(`${API_URL}/assistant/status`);
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

async function requestAssistantAction(actionId, verb) {
  const response = await fetch(`${API_URL}/assistant/actions/${actionId}/${verb}`, { method: "POST" });
  const data = await response.json().catch(() => ({}));
  return { ok: response.ok && data.ok === true, data };
}

const ASSISTANT_SUGGESTIONS = [
  "Revisa l'horari i digues-me què milloraries primer",
  "Quins grups tenen més d'una franja buida?",
  "Quins professors tenen més forats?",
];


function canShareSlotWithQuarter(existingActivity, candidateActivity) {
  if (!existingActivity || !candidateActivity) {
    return false;
  }

  if (!groupsOverlap(existingActivity.group, candidateActivity.group)) {
    return false;
  }

  const existingSuffix = getQuarterSuffix(existingActivity.subject) || getQuarterSuffix(existingActivity.group);
  const candidateSuffix = getQuarterSuffix(candidateActivity.subject) || getQuarterSuffix(candidateActivity.group);

  const existingBase = getSubjectBaseName(existingActivity.subject);
  const candidateBase = getSubjectBaseName(candidateActivity.subject);

  return Boolean(
    existingSuffix
      && candidateSuffix
      && existingSuffix !== candidateSuffix
      && existingBase
      && candidateBase
      && existingBase === candidateBase
  );
}

export default function App() {
  const workbookInputRef = useRef(null);
  const academicSpreadsheetInputRef = useRef(null);
  const [isImportingSpreadsheet, setIsImportingSpreadsheet] = useState(false);
  const [isClearingAll, setIsClearingAll] = useState(false);
  const [activities, setActivities] = useState([]);
  const [conflicts, setConflicts] = useState([]);
  const [academicSummary, setAcademicSummary] = useState(null);
  const [academicSubjects, setAcademicSubjects] = useState([]);
  const [generationStats, setGenerationStats] = useState(null);
  const [generatedUnscheduledActivities, setGeneratedUnscheduledActivities] = useState([]);
  const [draggedActivityId, setDraggedActivityId] = useState(null);
  const [dropTarget, setDropTarget] = useState(null);
  const [dropPreviewValid, setDropPreviewValid] = useState(true);
  const [isLoading, setIsLoading] = useState(true);
  const [isFetchingEntities, setIsFetchingEntities] = useState(false);
  const [teachers, setTeachers] = useState([]);
  const [groups, setGroups] = useState([]);
  const [rooms, setRooms] = useState([]);
  const [coordinationMeetings, setCoordinationMeetings] = useState([]);
  const [teachingAssignments, setTeachingAssignments] = useState([]);
  const [useSpreadsheetView, setUseSpreadsheetView] = useState(false);
  const [spreadsheetRows, setSpreadsheetRows] = useState([]);
  const [spreadsheetOriginalRows, setSpreadsheetOriginalRows] = useState([]);
  const [isSavingSpreadsheet, setIsSavingSpreadsheet] = useState(false);
  const [entitySheetOpen, setEntitySheetOpen] = useState({ teachers: false, groups: false, rooms: false, coordination: false });
  const [academicSearch, setAcademicSearch] = useState("");
  const [showInactiveTeachers, setShowInactiveTeachers] = useState(false);
  const [academicAssignmentGroupFilter, setAcademicAssignmentGroupFilter] = useState("");
  const [academicSort, setAcademicSort] = useState({ key: null, direction: "asc" });
  const [entitySheetRows, setEntitySheetRows] = useState({ teachers: [], groups: [], rooms: [], coordination: [] });
  const [entitySheetOriginal, setEntitySheetOriginal] = useState({ teachers: [], groups: [], rooms: [], coordination: [] });
  const [isSavingEntitySheet, setIsSavingEntitySheet] = useState({ teachers: false, groups: false, rooms: false, coordination: false });
  const [isGenerating, setIsGenerating] = useState(false);
  const [optimizeJob, setOptimizeJob] = useState(null);
  const [isExportingTemplates, setIsExportingTemplates] = useState(false);
  const [isImportingWorkbook, setIsImportingWorkbook] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [showAssistantChat, setShowAssistantChat] = useState(false);
  const [isMoreMenuOpen, setIsMoreMenuOpen] = useState(false);
  const [assistantMessages, setAssistantMessages] = useState([]);
  const [assistantInput, setAssistantInput] = useState("");
  const [isAssistantThinking, setIsAssistantThinking] = useState(false);
  const [assistantStatus, setAssistantStatus] = useState(null);
  const [suggestionsByActivity, setSuggestionsByActivity] = useState({});
  const [roomOptionsByActivity, setRoomOptionsByActivity] = useState({});
  const [isTogglingBreak, setIsTogglingBreak] = useState(false);
  const [isAccepting, setIsAccepting] = useState(false);
  const [error, setError] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!error) return undefined;
    const timer = setTimeout(() => setError(""), 5000);
    return () => clearTimeout(timer);
  }, [error]);

  // Els avisos d'èxit són temporals: surten com un "toast" i desapareixen sols.
  useEffect(() => {
    if (!successMessage) return undefined;
    const timer = setTimeout(() => setSuccessMessage(""), 3500);
    return () => clearTimeout(timer);
  }, [successMessage]);
  const [proposal, setProposal] = useState(null);
  const [proposals, setProposals] = useState([]);
  const [selectedProposalId, setSelectedProposalId] = useState(null);
  const [selectedActivityId, setSelectedActivityId] = useState(null);
  const moreMenuRef = useRef(null);
  const [activityRestrictionDraft, setActivityRestrictionDraft] = useState(null);
  const [isSavingActivityRestriction, setIsSavingActivityRestriction] = useState(false);
  const [selectedExplanation, setSelectedExplanation] = useState(null);
  const [isLoadingExplanation, setIsLoadingExplanation] = useState(false);
  const [explanationError, setExplanationError] = useState("");
  const [timetableView, setTimetableView] = useState("group");
  const [timetableEntity, setTimetableEntity] = useState("");
  const [selectedGroup, setSelectedGroup] = useState("");
  const [teacherFilter, setTeacherFilter] = useState("");
  const [teacherScheduleActivities, setTeacherScheduleActivities] = useState([]);
  const [roomFilter, setRoomFilter] = useState("");
  const [roomScheduleActivities, setRoomScheduleActivities] = useState([]);
  const [currentScreen, setCurrentScreen] = useState("timetable");
  const [academicTab, setAcademicTab] = useState("teachers");

  const [teacherDraft, setTeacherDraft] = useState({
    name: "",
    active: true,
    dedication_pct: "",
    dni: "",
    center_hours: "",
    coordination_name: "",
    coordination_hours: "",
    max_days: "",
  });
  const [teacherEdit, setTeacherEdit] = useState(null);
  const [teacherEditValues, setTeacherEditValues] = useState({
    name: "",
    active: true,
    dedication_pct: "",
    dni: "",
    center_hours: "",
    coordination_name: "",
    coordination_hours: "",
    max_days: "",
  });
  const [pdfShowDni, setPdfShowDni] = useState(false);
  const [teacherRestrictions, setTeacherRestrictions] = useState([]);
  const [savingWeeklyFlag, setSavingWeeklyFlag] = useState("");
  const [teacherRestrictionEditor, setTeacherRestrictionEditor] = useState("");
  const [teacherRestrictionDraft, setTeacherRestrictionDraft] = useState(createTeacherRestrictionDraft(""));
  const [isSavingTeacherRestrictions, setIsSavingTeacherRestrictions] = useState(false);
  const [groupRestrictions, setGroupRestrictions] = useState([]);
  const [groupRestrictionDraft, setGroupRestrictionDraft] = useState(createGroupRestrictionDraft(""));
  const [bulkSaveSelectedGroups, setBulkSaveSelectedGroups] = useState([]);
  const [isSavingGroupRestrictions, setIsSavingGroupRestrictions] = useState(false);
  const [availabilitySelectionAnchor, setAvailabilitySelectionAnchor] = useState(null);
  const [unavailableSelectionAnchor, setUnavailableSelectionAnchor] = useState(null);
  const [groupUnavailableSelectionAnchor, setGroupUnavailableSelectionAnchor] = useState(null);

  const [groupDraft, setGroupDraft] = useState({ name: "", tutor: "", active: true, is_split: false });
  const [groupEdit, setGroupEdit] = useState(null);
  const [groupEditValues, setGroupEditValues] = useState({ name: "", tutor: "", active: true });

  const [subjectDraft, setSubjectDraft] = useState({ name: "", group: "", weekly_hours: "", allowed_session_lengths: "" });
  const [subjectEdit, setSubjectEdit] = useState(null);
  const [subjectEditValues, setSubjectEditValues] = useState({ name: "", group: "", weekly_hours: "", allowed_session_lengths: "" });

  const [roomDraft, setRoomDraft] = useState({ name: "", capacity: "" });
  const [roomEdit, setRoomEdit] = useState(null);
  const [roomEditValues, setRoomEditValues] = useState({ name: "", capacity: "", unavailable_slots: [] });
  const [roomUnavailableSelectionAnchor, setRoomUnavailableSelectionAnchor] = useState(null);

  const [assignmentDraft, setAssignmentDraft] = useState({ teacher: "", subject: "", group: "", weekly_hours: "", preferred_room: "", fixed_day: "", fixed_start: "", preferred_day: "", max_session_days: "", consecutive_group: "" });
  const [assignmentEdit, setAssignmentEdit] = useState(null);
  const [assignmentEditValues, setAssignmentEditValues] = useState({ teacher: "", subject: "", group: "", weekly_hours: "", allowed_session_lengths: "", preferred_room: "", fixed_day: "", fixed_start: "", preferred_day: "", max_session_days: "", consecutive_group: "" });

  function parseSessionLengths(value) {
    return value
      .split("+")
      .map((part) => part.trim().replace(",", "."))
      .filter(Boolean)
      .map((part) => parseFloat(part))
      .filter((value) => !Number.isNaN(value));
  }

  function formatSessionLengths(lengths) {
    if (!Array.isArray(lengths)) {
      return "";
    }
    return lengths.map((value) => String(value)).join("+");
  }

  function splitConsecutiveGroup(value) {
    const [subject = "", teacher = ""] = String(value || "").split("::", 2);
    return { subject, teacher };
  }

  function resolveConsecutiveGroupValue(value, group, assignments) {
    const { subject, teacher } = splitConsecutiveGroup(value);
    if (!subject || teacher) {
      return value || "";
    }

    const matches = assignments.filter((assignment) => (
      assignment.group === group && assignment.subject === subject
    ));
    const legacyMatch = matches[matches.length - 1];
    return legacyMatch ? `${subject}::${legacyMatch.teacher || ""}` : value;
  }

  function consecutiveGroupLabel(value, group, assignments) {
    const resolved = resolveConsecutiveGroupValue(value, group, assignments);
    const { subject, teacher } = splitConsecutiveGroup(resolved);
    return teacher ? `${subject} · ${teacher}` : subject;
  }

  const availableSubjectOptions = useMemo(() => {
    const byName = new Map();
    academicSubjects.forEach((subject) => {
      if (subject?.name) {
        byName.set(subject.name, subject);
      }
    });
    teachingAssignments.forEach((assignment) => {
      if (assignment?.subject && !byName.has(assignment.subject)) {
        byName.set(assignment.subject, {
          name: assignment.subject,
          group: assignment.group || "",
          weekly_hours: assignment.weekly_hours || 0,
          allowed_session_lengths: assignment.allowed_session_lengths || [],
        });
      }
    });
    return Array.from(byName.values()).sort((first, second) => first.name.localeCompare(second.name));
  }, [academicSubjects, teachingAssignments]);

  function normalizeTeachingAssignment(assignment, index = 0) {
    const source = assignment?.record || assignment || {};
    const teacher = source.teacher ?? source.teacher_name ?? source.teacherName ?? source.professor ?? "";
    const subject = source.subject ?? source.subject_name ?? source.subjectName ?? "";
    const group = source.group ?? source.group_name ?? source.groupName ?? "";
    const weeklyHours = source.weekly_hours ?? source.weeklyHours ?? source.hours ?? source.weekly_hours ?? 0;
    const allowedSessionLengths = source.allowed_session_lengths ?? source.allowedSessionLengths ?? [];

    return {
      ...source,
      id: source.id ?? source.assignment_id ?? source.assignmentId ?? source.uuid ?? `${teacher}-${group}-${subject}-${index}`,
      teacher,
      subject,
      group,
      weekly_hours: weeklyHours,
      allowed_session_lengths: Array.isArray(allowedSessionLengths)
        ? allowedSessionLengths
        : parseSessionLengths(String(allowedSessionLengths || "")),
    };
  }

  async function loadData() {
    setIsLoading(true);
    setError("");

    try {
      const response = await fetch(`${API_URL}/scheduler/state`);
      const data = await response.json();

      setActivities((data.activities || []).map(normalizeTimetableActivity));
      setConflicts(data.conflicts || []);
      setProposal(data.proposal || null);
      setGenerationStats(data.generation_stats || null);
      setGeneratedUnscheduledActivities(data.unscheduled_activities || []);
    } catch {
      setError("No s'ha pogut carregar l'horari.");
    } finally {
      setIsLoading(false);
    }
  }

  async function downloadScheduleExport() {
    // Les hores de centre i de coordinació s'afegeixen en acceptar la proposta:
    // amb una proposta pendent el PDF sortiria incomplet.
    if (
      proposal &&
      !window.confirm(
        "Hi ha una proposta generada que encara no has acceptat.\n\n" +
          "El PDF no la reflecteix i no inclou les hores de centre ni de coordinació " +
          "fins que premis «Accepta proposta».\n\nVols descarregar-lo igualment?"
      )
    ) {
      return;
    }
    try {
      const response = await fetch(`${API_URL}/scheduler/export/pdf${pdfShowDni ? "?show_dni=true" : ""}`);
      if (!response.ok) {
        setError("No s'ha pogut generar el PDF dels horaris.");
        return;
      }
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "horaris.pdf";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch {
      setError("No s'ha pogut generar el PDF dels horaris.");
    }
  }

  async function loadTeacherSchedule(teacherName) {
    if (!teacherName) {
      setTeacherScheduleActivities([]);
      return;
    }

    try {
      const response = await fetch(`${API_URL}/scheduler/teacher/${encodeURIComponent(teacherName)}/schedule`);
      if (!response.ok) {
        setTeacherScheduleActivities([]);
        return;
      }
      const data = await response.json();
      setTeacherScheduleActivities((data.activities || []).map(normalizeTimetableActivity));
    } catch {
      setTeacherScheduleActivities([]);
    }
  }

  async function loadRoomSchedule(roomName) {
    if (!roomName) {
      setRoomScheduleActivities([]);
      return;
    }

    try {
      const response = await fetch(`${API_URL}/scheduler/room/${encodeURIComponent(roomName)}/schedule`);
      if (!response.ok) {
        setRoomScheduleActivities([]);
        return;
      }
      const data = await response.json();
      setRoomScheduleActivities((data.activities || []).map(normalizeTimetableActivity));
    } catch {
      setRoomScheduleActivities([]);
    }
  }

  async function clearActiveSchedule() {
    if (!window.confirm("Segur que vols buidar l'horari actiu? S'esborraran totes les activitats programades (no les dades acadèmiques de professors, grups, aules ni assignatures).")) {
      return;
    }
    setIsLoading(true);
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(`${API_URL}/scheduler/clear-active`, {
        method: "POST",
      });
      if (!response.ok) {
        throw new Error("No s'ha pogut buidar l'horari.");
      }
      await loadData();
      setSuccessMessage("L'horari actiu s'ha buidat.");
    } catch (err) {
      setError(err.message || "No s'ha pogut buidar l'horari.");
    } finally {
      setIsLoading(false);
    }
  }

  async function clearAllData() {
    if (!window.confirm(
      "Aquesta acció esborrarà totes les dades acadèmiques, l'horari actiu, les propostes i els requisits. No es pot desfer. Vols continuar?"
    )) {
      return;
    }

    setIsClearingAll(true);
    setIsLoading(true);
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(`${API_URL}/academic-data/clear-all`, { method: "DELETE" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) {
        throw new Error(data.detail || response.statusText || `HTTP ${response.status}`);
      }

      setProposals([]);
      setSelectedProposalId(null);
      setProposal(null);
      setActivities([]);
      setConflicts([]);
      setGenerationStats(null);
      setGeneratedUnscheduledActivities([]);
      setTeacherRestrictions([]);
      setGroupRestrictions([]);
      setGroupRestrictionDraft(createGroupRestrictionDraft(""));
      setSelectedGroup("");
      setTimetableEntity("");
      setTeacherFilter("");
      setRoomFilter("");
      setTeacherScheduleActivities([]);
      setRoomScheduleActivities([]);
      await refreshAcademicLists();
      setSuccessMessage("S'han esborrat totes les dades acadèmiques i de l'horari.");
    } catch (error) {
      setError(
        `No s'han pogut esborrar totes les dades: ${
          error instanceof Error ? error.message : "error desconegut"
        }`
      );
    } finally {
      setIsClearingAll(false);
      setIsLoading(false);
    }
  }

  async function loadAcademicSummary() {
    try {
      const response = await fetch(`${API_URL}/academic-data/summary`);
      if (!response.ok) {
        return;
      }
      const data = await response.json();
      setAcademicSummary(data);
      // fetch subjects with allowed session lengths
      try {
        const subjResp = await fetch(`${API_URL}/academic-data/subjects`);
        if (subjResp.ok) {
          const subjData = await subjResp.json();
          setAcademicSubjects(subjData || []);
        }
      } catch {
        // ignore
      }
    } catch {
      // ignore summary refresh errors to avoid blocking scheduler UI
    }
  }

  async function loadTimetableEntities() {
    setIsFetchingEntities(true);

    try {
      const [teachersResp, groupsResp, roomsResp, coordinationResp] = await Promise.all([
        fetch(`${API_URL}/academic-data/teachers`),
        fetch(`${API_URL}/academic-data/groups`),
        fetch(`${API_URL}/academic-data/rooms`),
        fetch(`${API_URL}/academic-data/coordination-meetings`),
      ]);

      if (teachersResp.ok) {
        setTeachers(await teachersResp.json());
      }
      if (groupsResp.ok) {
        setGroups(sortGroupsByOrder(await groupsResp.json()));
      }
      if (roomsResp.ok) {
        setRooms(await roomsResp.json());
      }
      if (coordinationResp.ok) {
        setCoordinationMeetings(await coordinationResp.json());
      }
      // fetch subjects and assignments too
      try {
        const [subjectsResp, assignmentsResp] = await Promise.all([
          fetch(`${API_URL}/academic-data/subjects`),
          fetch(`${API_URL}/academic-data/assignments`),
        ]);

        if (subjectsResp.ok) {
          const subj = await subjectsResp.json();
          setAcademicSubjects(subj || []);
        }
        if (assignmentsResp.ok) {
          const ass = await assignmentsResp.json();
          const assignmentsPayload = Array.isArray(ass)
            ? ass
            : Array.isArray(ass?.assignments)
              ? ass.assignments
              : [];
          setTeachingAssignments(assignmentsPayload.map((assignment, index) => normalizeTeachingAssignment(assignment, index)));
        }
      } catch {
        // ignore
      }
    } catch {
      // ignore entity load failures; timetable still works
    } finally {
      setIsFetchingEntities(false);
    }
  }

  async function loadTeacherRestrictions() {
    if (!teachers.length) {
      setTeacherRestrictions([]);
      return;
    }

    try {
      const results = await Promise.all(
        teachers.map(async (teacher) => {
          const response = await fetch(`${API_URL}/academic-data/teachers/${encodeURIComponent(teacher.name)}/restrictions`);
          if (!response.ok) {
            return createTeacherRestrictionDraft(teacher.name);
          }

          const data = await response.json();
          return {
            ...createTeacherRestrictionDraft(teacher.name),
            ...data,
            teacher: data.teacher || teacher.name,
            no_gaps: Boolean(data.no_gaps),
            max_days: data.max_days ?? "",
            max_hours_per_day: data.max_hours_per_day ?? "",
            max_consecutive_hours: data.max_consecutive_hours ?? "",
            preferred_availability: Array.isArray(data.preferred_availability) ? data.preferred_availability : [],
            unavailable_slots: Array.isArray(data.unavailable_slots) ? data.unavailable_slots : [],
          };
        })
      );

      setTeacherRestrictions(results);
    } catch {
      // ignore restriction loading failures
    }
  }

  // Marca o desmarca el claustre / la coordinació setmanal d'un professor. El
  // servidor no fa fusió parcial (un PATCH incomplet esborraria les franges), així
  // que es reenvia tota la fitxa amb només aquest camp canviat.
  async function setTeacherWeeklyFlag(teacherName, field, checked) {
    const current = teacherRestrictions.find((item) => item.teacher === teacherName) || createTeacherRestrictionDraft(teacherName);
    const previous = teacherRestrictions;
    const updated = { ...current, teacher: teacherName, [field]: checked };
    setTeacherRestrictions(
      teacherRestrictions.some((item) => item.teacher === teacherName)
        ? teacherRestrictions.map((item) => (item.teacher === teacherName ? updated : item))
        : [...teacherRestrictions, updated]
    );
    setSavingWeeklyFlag(teacherName);
    setError("");
    try {
      const response = await fetch(`${API_URL}/academic-data/teachers/${encodeURIComponent(teacherName)}/restrictions`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          teacher: teacherName,
          no_gaps: Boolean(updated.no_gaps),
          max_days: updated.max_days === "" || updated.max_days == null ? null : Number(updated.max_days),
          max_hours_per_day: updated.max_hours_per_day === "" || updated.max_hours_per_day == null ? null : Number(updated.max_hours_per_day),
          max_consecutive_hours: updated.max_consecutive_hours === "" || updated.max_consecutive_hours == null ? null : Number(updated.max_consecutive_hours),
          preferred_availability: updated.preferred_availability || [],
          unavailable_slots: updated.unavailable_slots || [],
          weekly_meeting_active: updated.weekly_meeting_active !== false,
          weekly_coordination_active: updated.weekly_coordination_active !== false,
        }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(typeof data.detail === "string" ? data.detail : `error ${response.status}`);
      }
    } catch (err) {
      setTeacherRestrictions(previous);
      setError(`No s'ha pogut desar el canvi de ${teacherName}: ${err.message}`);
    } finally {
      setSavingWeeklyFlag("");
    }
  }

  async function openTeacherRestrictionEditor(teacherName) {
    if (!teacherName) {
      setTeacherRestrictionEditor("");
      setTeacherRestrictionDraft(createTeacherRestrictionDraft(""));
      return;
    }

    const existing = teacherRestrictions.find((item) => item.teacher === teacherName);
    if (existing) {
      setTeacherRestrictionEditor(teacherName);
      setTeacherRestrictionDraft({
        ...createTeacherRestrictionDraft(teacherName),
        ...existing,
        teacher: teacherName,
        preferred_availability: Array.isArray(existing.preferred_availability) ? existing.preferred_availability : [],
        unavailable_slots: Array.isArray(existing.unavailable_slots) ? existing.unavailable_slots : [],
      });
      return;
    }

    try {
      const response = await fetch(`${API_URL}/academic-data/teachers/${encodeURIComponent(teacherName)}/restrictions`);
      if (!response.ok) {
        setTeacherRestrictionEditor(teacherName);
        setTeacherRestrictionDraft(createTeacherRestrictionDraft(teacherName));
        return;
      }

      const data = await response.json();
      setTeacherRestrictionEditor(teacherName);
      setTeacherRestrictionDraft({
        ...createTeacherRestrictionDraft(teacherName),
        ...data,
        teacher: teacherName,
        no_gaps: Boolean(data.no_gaps),
        max_days: data.max_days ?? "",
        max_hours_per_day: data.max_hours_per_day ?? "",
        max_consecutive_hours: data.max_consecutive_hours ?? "",
        preferred_availability: Array.isArray(data.preferred_availability) ? data.preferred_availability : [],
            unavailable_slots: Array.isArray(data.unavailable_slots) ? data.unavailable_slots : [],
      });
    } catch {
      setTeacherRestrictionEditor(teacherName);
      setTeacherRestrictionDraft(createTeacherRestrictionDraft(teacherName));
    }
  }

  function teacherTutorGroups(teacherName) {
    // Grups on consta com a tutor/a: ve del grup (Grups > Tutor) i el backend
    // el resumeix a `tutor_of` a GET /academic-data/teachers.
    const teacher = teachers.find((item) => item.name === teacherName);
    return teacher?.tutor_of || "";
  }

  async function saveTeacherRestrictions() {
    if (!teacherRestrictionDraft.teacher) {
      return;
    }

    setIsSavingTeacherRestrictions(true);
    setError("");
    setSuccessMessage("");

    try {
      const payload = {
        teacher: teacherRestrictionDraft.teacher,
        no_gaps: Boolean(teacherRestrictionDraft.no_gaps),
        max_days: teacherRestrictionDraft.max_days === "" ? null : Number(teacherRestrictionDraft.max_days),
        max_hours_per_day: teacherRestrictionDraft.max_hours_per_day === "" ? null : Number(teacherRestrictionDraft.max_hours_per_day),
        max_consecutive_hours: teacherRestrictionDraft.max_consecutive_hours === "" ? null : Number(teacherRestrictionDraft.max_consecutive_hours),
        preferred_availability: teacherRestrictionDraft.preferred_availability || [],
        unavailable_slots: teacherRestrictionDraft.unavailable_slots || [],
        weekly_meeting_active: Boolean(teacherRestrictionDraft.weekly_meeting_active),
        weekly_coordination_active: Boolean(teacherRestrictionDraft.weekly_coordination_active),
      };

      const response = await fetch(`${API_URL}/academic-data/teachers/${encodeURIComponent(teacherRestrictionDraft.teacher)}/restrictions`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(data.detail || "No s'ha pogut desar les restriccions del professor.");
      }

      await loadTeacherRestrictions();
      setSuccessMessage(`Restriccions desades per ${teacherRestrictionDraft.teacher}.`);
    } catch (err) {
      setError(err.message || "No s'ha pogut desar les restriccions del professor.");
    } finally {
      setIsSavingTeacherRestrictions(false);
    }
  }

  function renderTeacherRestrictionEditor() {
    if (!teacherRestrictionEditor) {
      return (
        <p className="muted">Seleccioneu un professor de la llista per editar-ne les hores disponibles i les restriccions.</p>
      );
    }

    return (
      <div className="restriction-editor">
        <div className="restriction-editor-header">
          <h3>{teacherRestrictionEditor}</h3>
          <button type="button" onClick={() => openTeacherRestrictionEditor("")}>Tanca</button>
        </div>
        {teacherTutorGroups(teacherRestrictionEditor) && (
          <div className="muted" style={{ marginBottom: 8 }}>
            Tutor/a de: {teacherTutorGroups(teacherRestrictionEditor)}
          </div>
        )}

        <div className="restriction-quick-fields">
          <label className="restriction-checkbox">
            <input
              type="checkbox"
              checked={Boolean(teacherRestrictionDraft.no_gaps)}
              onChange={(event) => setTeacherRestrictionDraft({ ...teacherRestrictionDraft, no_gaps: event.target.checked })}
            />
            Sense buits
          </label>
          <label className="restriction-number-field" title="Nombre màxim de dies de classe per setmana (buit = sense límit).">
            Màx. dies de classe/setmana
            <input
              type="number"
              min="0"
              className="hours-input"
              value={teacherRestrictionDraft.max_days}
              onChange={(event) => setTeacherRestrictionDraft({ ...teacherRestrictionDraft, max_days: event.target.value })}
            />
          </label>
          <label className="restriction-number-field">
            Màx. hores/dia
            <input
              type="number"
              min="0"
              className="hours-input"
              value={teacherRestrictionDraft.max_hours_per_day}
              onChange={(event) => setTeacherRestrictionDraft({ ...teacherRestrictionDraft, max_hours_per_day: event.target.value })}
            />
          </label>
          <label className="restriction-number-field">
            Màx. hores consecutives
            <input
              type="number"
              min="0"
              className="hours-input"
              value={teacherRestrictionDraft.max_consecutive_hours}
              onChange={(event) => setTeacherRestrictionDraft({ ...teacherRestrictionDraft, max_consecutive_hours: event.target.value })}
            />
          </label>
          <label className="restriction-checkbox" title="Dimecres 14:00-15:00. Si està activat, es resta 1h de les hores de centre.">
            <input
              type="checkbox"
              checked={Boolean(teacherRestrictionDraft.weekly_meeting_active)}
              onChange={(event) => setTeacherRestrictionDraft({ ...teacherRestrictionDraft, weekly_meeting_active: event.target.checked })}
            />
            Reunió claustre (dimecres 14-15h)
          </label>
          <label className="restriction-checkbox" title="Dimecres 15:00-16:00. Si està activat, es resta 1h de les hores de coordinació.">
            <input
              type="checkbox"
              checked={Boolean(teacherRestrictionDraft.weekly_coordination_active)}
              onChange={(event) => setTeacherRestrictionDraft({ ...teacherRestrictionDraft, weekly_coordination_active: event.target.checked })}
            />
            Coordinació (dimecres 15-16h)
          </label>
        </div>

        <div className="restriction-section">
          <h4>Disponibilitat preferida</h4>
          <div className="restriction-presets">
            <button type="button" onClick={() => applyAvailabilityPreset("matí", teacherRestrictionDraft, setTeacherRestrictionDraft)}>Matí</button>
            <button type="button" onClick={() => applyAvailabilityPreset("tarda", teacherRestrictionDraft, setTeacherRestrictionDraft)}>Tarda</button>
            <button type="button" onClick={() => applyAvailabilityPreset("dia-complet", teacherRestrictionDraft, setTeacherRestrictionDraft)}>Dia complet</button>
            <button type="button" className="ghost" onClick={() => clearAvailabilitySelection(teacherRestrictionDraft, setTeacherRestrictionDraft)}>Neteja selecció</button>
          </div>
          <p className="restriction-hint">Clic simple per activar o desactivar una franja. Maj + clic per seleccionar un rang.</p>
          <div className="availability-grid-wrap">
            <table className="availability-grid">
              <thead>
                <tr>
                  <th></th>
                  {HOURS.map((hour) => (
                    <th key={hour}>{hour}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {DAYS.map((day) => (
                  <tr key={day}>
                    <td className="availability-grid-daylabel">{dayAbbr(day)}</td>
                    {HOURS.map((hour) => {
                      const slotKey = `${day}-${hour}`;
                      const isPreferred = teacherRestrictionDraft.preferred_availability.includes(slotKey);
                      return (
                        <td key={slotKey}>
                          <button
                            type="button"
                            className={`availability-cell${isPreferred ? " availability-cell--preferred" : ""}`}
                            onMouseDown={(event) => { event.preventDefault(); if (!event.shiftKey) setAvailabilitySelectionAnchor(slotKey); }}
                            onClick={(event) => updateAvailabilitySelection(slotKey, event, teacherRestrictionDraft, setTeacherRestrictionDraft)}
                          />
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="restriction-section">
          <h4>Franges no disponibles</h4>
          <div className="restriction-presets" style={{ alignItems: "center", marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>Dies que ve:</strong>
            {DAYS.map((day) => {
              const available = !isDayFullyBlocked(teacherRestrictionDraft, day);
              return (
                <button
                  key={day}
                  type="button"
                  className={available ? "primary" : ""}
                  aria-pressed={available}
                  title={available ? `Ve ${day.toLowerCase()}. Premeu per bloquejar tot el dia.` : `No ve ${day.toLowerCase()}. Premeu per tornar-lo a obrir.`}
                  onClick={() => toggleDayAvailability(day, teacherRestrictionDraft, setTeacherRestrictionDraft)}
                >
                  {dayAbbr(day)}
                </button>
              );
            })}
          </div>
          <div className="restriction-presets">
            <button type="button" onClick={() => applyUnavailablePreset("no-abans-10", teacherRestrictionDraft, setTeacherRestrictionDraft)}>No abans de les 10:00</button>
            <button type="button" onClick={() => applyUnavailablePreset("no-abans-15", teacherRestrictionDraft, setTeacherRestrictionDraft)}>No abans de les 15:00</button>
            <button type="button" onClick={() => applyUnavailablePreset("no-despres-17", teacherRestrictionDraft, setTeacherRestrictionDraft)}>No després de les 17:00</button>
            <button type="button" onClick={() => applyUnavailablePreset("entre-10-14", teacherRestrictionDraft, setTeacherRestrictionDraft)}>Entre les 10:00 i les 14:00</button>
            <button type="button" onClick={() => applyUnavailablePreset("nomes-matins", teacherRestrictionDraft, setTeacherRestrictionDraft)}>Només matins</button>
            <button type="button" onClick={() => applyUnavailablePreset("nomes-tardes", teacherRestrictionDraft, setTeacherRestrictionDraft)}>Només tardes</button>
            <button type="button" className="ghost" onClick={() => clearAvailabilitySelection(teacherRestrictionDraft, setTeacherRestrictionDraft, "unavailable_slots", setUnavailableSelectionAnchor)}>Neteja selecció</button>
          </div>
          <p className="restriction-hint">
            Clic simple per marcar/desmarcar una franja no disponible. Maj + clic per seleccionar un rang.
          </p>
          <div className="availability-grid-wrap">
            <table className="availability-grid">
              <thead>
                <tr>
                  <th></th>
                  {HOURS.map((hour) => (
                    <th key={hour}>{hour}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {DAYS.map((day) => (
                  <tr key={day}>
                    <td className="availability-grid-daylabel">{dayAbbr(day)}</td>
                    {HOURS.map((hour) => {
                      const slotKey = `${day}-${hour}`;
                      const isUnavailable = teacherRestrictionDraft.unavailable_slots.includes(slotKey);
                      const cellClass = isUnavailable
                        ? "availability-cell availability-cell--unavailable"
                        : "availability-cell";
                      return (
                        <td key={slotKey}>
                          <button
                            type="button"
                            className={cellClass}
                            onMouseDown={(event) => { event.preventDefault(); if (!event.shiftKey) setUnavailableSelectionAnchor(slotKey); }}
                            onClick={(event) => updateAvailabilitySelection(slotKey, event, teacherRestrictionDraft, setTeacherRestrictionDraft, "unavailable_slots", unavailableSelectionAnchor, setUnavailableSelectionAnchor)}
                          />
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <button type="button" className="primary restriction-save-button" onClick={saveTeacherRestrictions} disabled={isSavingTeacherRestrictions}>
          {isSavingTeacherRestrictions ? "S'està desant..." : "Desa restriccions"}
        </button>
      </div>
    );
  }

  async function loadGroupRestrictions(groupName) {
    if (!groupName) {
      setGroupRestrictionDraft(createGroupRestrictionDraft(""));
      setGroupRestrictions([]);
      return;
    }

    const embeddedGroup = groups.find((group) => (
      String(group?.name || "").trim().toLowerCase() === String(groupName).trim().toLowerCase()
    ));
    let data = embeddedGroup || {};

    try {
      const response = await fetch(`${API_URL}/academic-data/groups/${encodeURIComponent(groupName)}/restrictions`);
      if (response.ok) {
        data = { ...data, ...(await response.json()) };
      }
    } catch {
    }

    const nextDraft = {
      ...createGroupRestrictionDraft(groupName),
      ...data,
      group: data.group || groupName,
      no_gaps: Boolean(data.no_gaps),
      max_hours_per_day: data.max_hours_per_day ?? "",
      max_consecutive_hours: data.max_consecutive_hours ?? "",
      max_days: data.max_days ?? "",
      preferred_availability: Array.isArray(data.preferred_availability) ? data.preferred_availability : [],
      unavailable_slots: Array.isArray(data.unavailable_slots)
        ? data.unavailable_slots.map(normalizeAvailabilitySlot).filter(Boolean)
        : [],
      daily_start_time: data.daily_start_time || "",
      daily_max_end_time: data.daily_max_end_time || "",
      daily_windows: data.daily_windows && typeof data.daily_windows === "object" ? data.daily_windows : {},
      break_days: Array.isArray(data.break_days) ? data.break_days : [],
      break_slots: Array.isArray(data.break_slots) ? data.break_slots : [],
      locked: Boolean(data.locked),
    };
    setGroupRestrictionDraft(nextDraft);
    setGroupRestrictions((current) => {
      const others = current.filter((item) => item.group !== groupName);
      return [...others, { ...nextDraft, group: groupName }];
    });
  }

  async function saveGroupRestrictions(updatedDraft = groupRestrictionDraft) {
    if (!updatedDraft.group) {
      return;
    }

    setIsSavingGroupRestrictions(true);
    setError("");
    setSuccessMessage("");

    try {
      const payload = {
        group: updatedDraft.group,
        no_gaps: Boolean(updatedDraft.no_gaps),
        max_hours_per_day: updatedDraft.max_hours_per_day === "" ? null : Number(updatedDraft.max_hours_per_day),
        max_consecutive_hours: updatedDraft.max_consecutive_hours === "" ? null : Number(updatedDraft.max_consecutive_hours),
        max_days: updatedDraft.max_days === "" || updatedDraft.max_days === null || updatedDraft.max_days === undefined ? null : Number(updatedDraft.max_days),
        preferred_availability: updatedDraft.preferred_availability || [],
        unavailable_slots: updatedDraft.unavailable_slots || [],
        daily_start_time: updatedDraft.daily_start_time || "",
        daily_max_end_time: updatedDraft.daily_max_end_time || "",
        daily_windows: updatedDraft.daily_windows || {},
        break_days: updatedDraft.break_days || [],
        break_slots: updatedDraft.break_slots || [],
        locked: Boolean(updatedDraft.locked),
      };

      const response = await fetch(`${API_URL}/academic-data/groups/${encodeURIComponent(updatedDraft.group)}/restrictions`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(data.detail || "No s'ha pogut desar les restriccions del grup.");
      }

      await loadGroupRestrictions(updatedDraft.group);
      await loadTimetableEntities();
      setSuccessMessage(`Restriccions desades per ${updatedDraft.group}.`);
    } catch (err) {
      setError(err.message || "No s'ha pogut desar les restriccions del grup.");
    } finally {
      setIsSavingGroupRestrictions(false);
    }
  }

  async function toggleGroupLock(groupName, nextLocked) {
    if (!groupName) {
      return;
    }

    setIsSavingGroupRestrictions(true);
    setError("");
    setSuccessMessage("");

    try {
      // Es recarrega l'estat complet de les restriccions abans de desar per no
      // arrossegar valors obsolets del formulari a altres camps (el PATCH no fa
      // merge parcial de tots els camps al backend).
      const response = await fetch(`${API_URL}/academic-data/groups/${encodeURIComponent(groupName)}/restrictions`);
      const data = response.ok ? await response.json().catch(() => ({})) : {};
      const baseDraft = {
        ...createGroupRestrictionDraft(groupName),
        ...data,
        group: groupName,
        locked: nextLocked,
      };
      await saveGroupRestrictions(baseDraft);
      if (selectedGroup === groupName) {
        await loadGroupRestrictions(groupName);
      }
    } catch (err) {
      setError(err.message || "No s'ha pogut actualitzar el bloqueig del grup.");
      setIsSavingGroupRestrictions(false);
    }
  }

  async function saveGroupRestrictionsForAllGroups() {
    const targetGroups = timetableGroupOptions.filter((group) => bulkSaveSelectedGroups.includes(group.name));
    if (!targetGroups.length) {
      setError("Selecciona almenys un grup abans de desar-ho per a diversos grups.");
      return;
    }
    if (
      !window.confirm(
        `Vols aplicar aquestes restriccions (hores màx., franges, dies...) als ${targetGroups.length} grups seleccionats (${targetGroups.map((g) => g.name).join(", ")})? Els descansos propis de cada grup no es tocaran.`
      )
    ) {
      return;
    }

    setIsSavingGroupRestrictions(true);
    setError("");
    setSuccessMessage("");

    // Nomes s'apliquen les restriccions generals; break_days/break_slots
    // s'ometen expressament perque cada grup manté el seu propi descans
    // (el backend preserva el valor existent quan no s'envia el camp).
    const sharedPayload = {
      no_gaps: Boolean(groupRestrictionDraft.no_gaps),
      max_hours_per_day: groupRestrictionDraft.max_hours_per_day === "" ? null : Number(groupRestrictionDraft.max_hours_per_day),
      max_consecutive_hours: groupRestrictionDraft.max_consecutive_hours === "" ? null : Number(groupRestrictionDraft.max_consecutive_hours),
      max_days: groupRestrictionDraft.max_days === "" || groupRestrictionDraft.max_days === null || groupRestrictionDraft.max_days === undefined ? null : Number(groupRestrictionDraft.max_days),
      preferred_availability: groupRestrictionDraft.preferred_availability || [],
      unavailable_slots: groupRestrictionDraft.unavailable_slots || [],
      daily_start_time: groupRestrictionDraft.daily_start_time || "",
      daily_max_end_time: groupRestrictionDraft.daily_max_end_time || "",
      daily_windows: groupRestrictionDraft.daily_windows || {},
    };

    const failedGroups = [];
    let successCount = 0;

    for (const group of targetGroups) {
      try {
        const response = await fetch(`${API_URL}/academic-data/groups/${encodeURIComponent(group.name)}/restrictions`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ group: group.name, ...sharedPayload }),
        });
        if (!response.ok) {
          let reason = `error ${response.status}`;
          try {
            const body = await response.json();
            const detail = body?.detail;
            reason = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map((item) => item?.msg).filter(Boolean).join("; ") : reason;
          } catch {
            // es manté el codi d'error
          }
          failedGroups.push(`${group.name} (${reason})`);
        } else {
          successCount += 1;
        }
      } catch {
        failedGroups.push(`${group.name} (no s'ha pogut connectar amb el servidor: és engegat el backend?)`);
      }
    }

    if (selectedGroup) {
      await loadGroupRestrictions(selectedGroup);
    }
    await loadTimetableEntities();

    if (failedGroups.length > 0) {
      setError(`Desat a ${successCount} grups, però ha fallat per: ${failedGroups.join(", ")}.`);
    } else {
      setSuccessMessage(`Restriccions aplicades als ${successCount} grups (descansos propis mantinguts).`);
    }
    setIsSavingGroupRestrictions(false);
  }

  async function toggleSelectedGroupNoGaps() {
    if (!selectedGroup) {
      return;
    }

    const nextDraft = {
      ...createGroupRestrictionDraft(selectedGroup),
      ...groupRestrictionDraft,
      group: selectedGroup,
      no_gaps: !Boolean(groupRestrictionDraft.no_gaps),
    };

    setGroupRestrictionDraft(nextDraft);
    await saveGroupRestrictions(nextDraft);
  }

  async function downloadSpreadsheet(url, fallbackName) {
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(url);
      if (!response.ok) {
        setError("No s'ha pogut descarregar el full de càlcul.");
        return;
      }
      const blob = await response.blob();
      const objectUrl = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      const disposition = response.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename=([^;]+)/);
      link.download = match ? match[1].trim() : fallbackName;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(objectUrl);
    } catch {
      setError("No s'ha pogut descarregar el full de càlcul.");
    }
  }

  function downloadBlankSpreadsheet() {
    return downloadSpreadsheet(`${API_URL}/academic-data/spreadsheet/blank`, "EMAD-model-buit.xlsx");
  }

  function downloadCurrentSpreadsheet() {
    return downloadSpreadsheet(`${API_URL}/academic-data/spreadsheet/current`, "EMAD-dades-actuals.xlsx");
  }

  async function onAcademicSpreadsheetSelected(event) {
    const file = event.target?.files?.[0];
    event.target.value = "";
    if (!file) return;

    if (!window.confirm("Això substituirà tots els professors, grups, assignatures i aules actuals pel contingut d'aquest full de càlcul. Vols continuar?")) {
      return;
    }

    setIsImportingSpreadsheet(true);
    setError("");
    setSuccessMessage("");
    try {
      const formData = new FormData();
      formData.append("file", file);
      const response = await fetch(`${API_URL}/academic-data/spreadsheet/import`, {
        method: "POST",
        body: formData,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) {
        throw new Error(data.detail || response.statusText || `HTTP ${response.status}`);
      }
      setSuccessMessage(
        `Importat: ${data.teachers} professors, ${data.groups} grups, ${data.assignments} assignacions, ${data.rooms} aules.`
      );
      await refreshAcademicLists();
      await loadTeacherRestrictions();
    } catch (error) {
      if (error instanceof TypeError) {
        setError(
          `No s'ha pogut contactar amb l'API (${API_URL || "mateix origen"}). ` +
          "Comprova la configuració VITE_API_URL del desplegament."
        );
      } else {
        setError(
          `No s'ha pogut importar el full de càlcul: ${
            error instanceof Error ? error.message : "error desconegut"
          }`
        );
      }
    } finally {
      setIsImportingSpreadsheet(false);
    }
  }

  async function generateProposal() {
    setIsGenerating(true);
    setError("");
    setSuccessMessage("");

    try {
      let response = await fetch(`${API_URL}/scheduler/optimize`, { method: "POST" });
      let job = await response.json();
      while (response.ok && job.state === "running") {
        setOptimizeJob(job);
        if (job.result?.best_proposal) {
          const initialProposal = job.result.best_proposal;
          setProposal(initialProposal);
          setProposals(job.result.proposals || [initialProposal]);
          setSelectedProposalId(initialProposal.id);
          setGenerationStats(job.result.statistics || null);
          setGeneratedUnscheduledActivities(job.result.unscheduled_activities || []);
          setActivities((initialProposal.activities || []).map((activity) => ({
            ...normalizeTimetableActivity(activity),
            id: activity.id,
            subject: activity.subject,
            teacher: activity.teacher,
            group: activity.group,
            room: activity.room,
            day: normalizeTimetableActivity(activity).day,
            start: normalizeTimetableActivity(activity).start,
          })));
          setConflicts(initialProposal.conflicts || []);
        }
        await new Promise((resolve) => setTimeout(resolve, 3000));
        response = await fetch(`${API_URL}/scheduler/optimize/status`);
        job = await response.json();
      }

      if (!response.ok || job.state !== "done") {
        throw new Error(job.detail || job.message || "No s'ha pogut generar la proposta.");
      }
      const data = job.result;

      setProposal(data.best_proposal || null);
      setProposals(data.proposals || []);
      setSelectedProposalId(data.best_proposal?.id || (data.proposals?.[0]?.id || null));
      setGenerationStats(data.statistics || null);
      setGeneratedUnscheduledActivities(data.unscheduled_activities || []);
      const activeProposal = data.proposals?.find((p) => p.id === (data.best_proposal?.id || (data.proposals?.[0]?.id || null))) || data.best_proposal;
      setActivities(((activeProposal?.activities || data.best_proposal?.activities) || []).map((activity) => ({
        ...normalizeTimetableActivity(activity),
        id: activity.id,
        subject: activity.subject,
        teacher: activity.teacher,
        group: activity.group,
        room: activity.room,
        day: normalizeTimetableActivity(activity).day,
        start: normalizeTimetableActivity(activity).start,
      })));
      setConflicts(data.best_proposal?.conflicts || []);
      await refreshAcademicLists();
    } catch (err) {
      setProposal(null);
      setGenerationStats(null);
      setGeneratedUnscheduledActivities([]);
      setError(err.message || "No s'ha pogut generar la proposta.");
    } finally {
      setIsGenerating(false);
      setOptimizeJob(null);
    }
  }

  async function generateExcelTemplates() {
    setIsExportingTemplates(true);
    setError("");
    setSuccessMessage("");

    try {
      const response = await fetch(`${API_URL}/exports/excel/templates/generate`, {
        method: "POST",
      });
      const data = await response.json();

      if (!response.ok || !data.ok) {
        throw new Error(data.detail || "No s'han pogut generar les plantilles Excel.");
      }

      setSuccessMessage(
        `Plantilles Excel generades (${data.files?.length || 0} fitxers) a: ${data.output_folder}`
      );
    } catch (err) {
      setError(err.message || "No s'han pogut generar les plantilles Excel.");
    } finally {
      setIsExportingTemplates(false);
    }
  }

  function openWorkbookSelector() {
    workbookInputRef.current?.click();
  }

  async function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = String(reader.result || "");
        const parts = result.split(",");
        resolve(parts.length > 1 ? parts[1] : "");
      };
      reader.onerror = () => reject(new Error("No s'ha pogut llegir el fitxer"));
      reader.readAsDataURL(file);
    });
  }

  async function importAcademicWorkbook(event) {
    const selected = Array.from(event.target.files || []);
    if (selected.length === 0) {
      return;
    }

    setIsImportingWorkbook(true);
    setError("");
    setSuccessMessage("");

    try {
      const files = await Promise.all(
        selected.map(async (file) => ({
          name: file.name,
          workbook_base64: await readFileAsBase64(file),
        }))
      );

      const response = await fetch(`${API_URL}/imports/excel/academic-workbook/import`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ files }),
      });
      const data = await response.json();

      if (!response.ok || !data.ok) {
        const issues = data?.detail?.issues || [];
        if (issues.length > 0) {
          const formatted = issues
            .slice(0, 4)
            .map((issue) => `${issue.worksheet} R${issue.row}${issue.column}: ${issue.message}`)
            .join(" | ");
          throw new Error(`Errors de validació: ${formatted}`);
        }
        throw new Error(data?.detail || "No s'ha pogut importar el workbook acadèmic.");
      }

      setSuccessMessage(
        `Teachers imported: ${data.summary?.teachers_imported || 0} · Groups imported: ${data.summary?.groups_imported || 0} · Subjects imported: ${data.summary?.subjects_imported || 0} · Teaching assignments: ${data.summary?.teaching_assignments || 0} · Warnings: ${data.summary?.warnings || 0}`
      );

      await loadAcademicSummary();
      await loadTimetableEntities();
      await loadData();
    } catch (err) {
      setError(err.message || "No s'ha pogut importar el workbook acadèmic.");
    } finally {
      setIsImportingWorkbook(false);
      event.target.value = "";
    }
  }

  async function acceptProposal() {
    if (!proposal?.id) {
      return;
    }

    setIsAccepting(true);
    setError("");
    setSuccessMessage("");

    try {
      const response = await fetch(`${API_URL}/scheduler/proposal/${proposal.id}/accept`, {
        method: "POST",
      });
      const data = await response.json();

      if (!response.ok || !data.ok) {
        if (data.error === "unscheduled_activities_pending") {
          throw new Error("Encara hi ha activitats sense franja. Cal ubicar-les abans d'acceptar la proposta.");
        }
        if (Array.isArray(data.conflicts) && data.conflicts.length > 0) {
          const details = data.conflicts
            .map((conflict) => conflict.message)
            .filter(Boolean)
            .join(" · ");
          throw new Error(
            `No s'ha pogut acceptar la proposta: hi ha ${data.conflicts.length} conflicte(s) real(s) a l'horari final.${
              details ? ` ${details}` : ""
            }`
          );
        }
        throw new Error(data.detail || "No s'ha pogut acceptar la proposta.");
      }

      setProposal(null);
      setGenerationStats(null);
      setGeneratedUnscheduledActivities([]);
      await loadData();

      setSuccessMessage("La proposta s'ha acceptat i ara és l'horari actiu.");
    } catch (err) {
      setError(err.message || "No s'ha pogut acceptar la proposta.");
    } finally {
      setIsAccepting(false);
    }
  }

  useEffect(() => {
    loadData();
    loadAcademicSummary();
    loadTimetableEntities();
  }, []);

  useEffect(() => {
    if (!selectedProposalId || !proposals.length) return;
    const selected = proposals.find((p) => p.id === selectedProposalId) || null;
    if (!selected) return;
    setProposal(selected);
    setActivities((selected.activities || []).map((activity) => ({
      ...normalizeTimetableActivity(activity),
      id: activity.id,
      subject: activity.subject,
      teacher: activity.teacher,
      group: activity.group,
      room: activity.room,
      day: normalizeTimetableActivity(activity).day,
      start: normalizeTimetableActivity(activity).start,
    })));
    setConflicts(selected.conflicts || []);
  }, [selectedProposalId]);

  useEffect(() => {
    if (currentScreen === "academic" && (academicTab === "teachers" || academicTab === "teacher-restrictions")) {
      loadTeacherRestrictions();
    }
  }, [currentScreen, academicTab, teachers.length]);

  const timetableGroupOptions = useMemo(() => {
    const parentGroups = [];
    const seenGroups = new Set();

    const sourceGroups = [
      ...groups.map((group) => group?.name),
      ...activities.map((activity) => activity?.group),
    ];

    sourceGroups.forEach((groupName) => {
      individualGroupNames(groupName).forEach((name) => {
        const parentName = getGroupParentName(name);
        if (!parentName || seenGroups.has(parentName)) {
          return;
        }

        seenGroups.add(parentName);
        parentGroups.push({ name: parentName });
      });
    });

    return parentGroups.sort((first, second) => compareGroupNames(first.name, second.name));
  }, [groups, activities]);

  useEffect(() => {
    if (!timetableGroupOptions.length) {
      setSelectedGroup("");
      return;
    }

    // Si s'està consultant l'horari complet d'un professor o d'una aula, no
    // hem de tornar a seleccionar cap grup automàticament: l'usuari ha
    // buidat selectedGroup expressament i volem veure TOTS els grups.
    if (teacherFilter || roomFilter) {
      return;
    }

    setSelectedGroup((current) => {
      if (current && timetableGroupOptions.some((group) => group.name === current)) {
        return current;
      }
      return timetableGroupOptions[0]?.name || "";
    });
  }, [timetableGroupOptions, teacherFilter, roomFilter]);

  useEffect(() => {
    if (selectedGroup) {
      loadGroupRestrictions(selectedGroup);
    }
  }, [selectedGroup]);

  useEffect(() => {
    loadTeacherSchedule(teacherFilter);
  }, [teacherFilter, activities]);

  useEffect(() => {
    loadRoomSchedule(roomFilter);
  }, [roomFilter, activities]);

  const filteredActivities = useMemo(() => {
    let nextActivities = teacherFilter && teacherScheduleActivities.length > 0
      ? teacherScheduleActivities
      : activities;

    if (roomFilter && roomScheduleActivities.length > 0) {
      nextActivities = roomScheduleActivities;
    }

    if (selectedGroup) {
      if (!teacherFilter && !roomFilter) {
        nextActivities = nextActivities.filter((activity) => activityBelongsToGroup(activity?.group, selectedGroup));
      }
      if (!teacherFilter && !roomFilter) {
        nextActivities = nextActivities.filter((activity) => !isNonLectiveTutoriaActivity(activity));
      }
    }

    if (teacherFilter) {
      // Una assignatura amb dos professors ("A, B") surt al calendari de tots dos.
      nextActivities = nextActivities.filter((activity) => String(activity.teacher || "").split(",").map((name) => name.trim()).includes(teacherFilter));
    }

    if (roomFilter) {
      nextActivities = nextActivities.filter((activity) => activity.room === roomFilter);
    }

    return nextActivities;
  }, [activities, selectedGroup, teacherFilter, teacherScheduleActivities, roomFilter, roomScheduleActivities]);

  const selectedGroupTutorInfo = useMemo(() => {
    if (!selectedGroup) {
      return null;
    }

    const group = groups.find((item) => individualGroupNames(item?.name)
      .some((name) => name.toLowerCase() === selectedGroup.toLowerCase()));
    const tutor = String(group?.tutor || "").trim();
    if (!tutor) {
      return null;
    }

    const tutoringSlots = [...new Set((activities || [])
      .filter((activity) => isNonLectiveTutoriaActivity(activity)
        && activityBelongsToGroup(activity?.group, selectedGroup))
      .map((activity) => [activity.day, activity.start].filter(Boolean).join(" "))
      .filter(Boolean))];

    return { tutor, tutoringSlots, isPfiGroup: selectedGroup.trim().toLowerCase() === "pfi" };
  }, [activities, groups, selectedGroup]);

  const syntheticBreakActivities = useMemo(() => {
    if (!selectedGroup || teacherFilter || roomFilter) {
      return [];
    }

    const breakSlots = groupRestrictionDraft.break_slots || [];
    if (!breakSlots.length) {
      return [];
    }

    return breakSlots
      .map((slotLabel) => {
        const [rawDay, rawStart] = String(slotLabel || "").split(" ");
        const day = normalizeDayLabel(rawDay);
        const start = String(rawStart || "").trim();
        if (!DAYS.includes(day) || !HOURS.includes(start)) {
          return null;
        }

        const alreadyExists = (activities || []).some((item) => {
          const subject = String(item?.subject || "").trim().toLowerCase();
          return (
            subject === "descans"
            && activityBelongsToGroup(item?.group, selectedGroup)
            && normalizeDayLabel(item?.day) === day
            && String(item?.start) === start
          );
        });
        if (alreadyExists) {
          return null;
        }

        return {
          id: `break-${selectedGroup}-${day}-${start}`,
          subject: "Descans",
          teacher: "",
          group: selectedGroup,
          room: "",
          day,
          start,
          duration: 1,
          isSyntheticBreak: true,
        };
      })
      .filter(Boolean);
  }, [activities, groupRestrictionDraft.break_slots, selectedGroup, teacherFilter, roomFilter]);

  const visibleTimetableActivities = useMemo(
    () => [...filteredActivities, ...syntheticBreakActivities],
    [filteredActivities, syntheticBreakActivities]
  );

  const mergedTimetableActivities = useMemo(
    () => mergeContiguousActivities(visibleTimetableActivities),
    [visibleTimetableActivities]
  );

  const groupBreakDays = useMemo(() => {
    if (!selectedGroup) return new Set();
    return new Set(groupRestrictionDraft.break_days || []);
  }, [selectedGroup, groupRestrictionDraft.break_days]);

  const activitiesBySlot = useMemo(() => {
    return mergedTimetableActivities.reduce((slots, activity) => {
      const key = activityKey(activity);

      if (!slots[key]) {
        slots[key] = [];
      }

      slots[key].push(activity);

      return slots;
    }, {});
  }, [mergedTimetableActivities]);

  const visibleActivitiesBySlot = useMemo(() => {
    return Object.entries(activitiesBySlot).reduce((slots, [slotKey, slotActivities]) => {
      slots[slotKey] = getVisibleActivitiesForSlot(slotActivities, selectedGroup);
      return slots;
    }, {});
  }, [activitiesBySlot, selectedGroup]);

  // Dues activitats poden solapar-se en el temps sense compartir el mateix
  // inici (p. ex. una de mitja hora que comença enmig d'una altra de més
  // llarga). Com que cada franja es renderitza en un div independent
  // posicionat a la mateixa cel·la de la graella CSS, sense aquest càlcul
  // es tapen completament l'una a l'altra. Aquí es detecten els solapaments
  // reals (per dia) i s'assigna una columna a cada bloc perquè es mostrin
  // en paral·lel, l'un al costat de l'altre.
  const dayLayoutBlocks = useMemo(() => {
    const blocksByDay = {};

    Object.entries(visibleActivitiesBySlot).forEach(([slotKey, slotActivities]) => {
      if (!slotActivities.length) {
        return;
      }
      const [day, hour] = slotKey.split("-");
      const hourRow = HOURS.indexOf(hour);
      if (hourRow === -1) {
        return;
      }
      const maxDuration = Math.max(1, ...slotActivities.map((activity) => Number(activity.duration) || 1));
      const rowSpan = Math.min(maxDuration, HOURS.length - hourRow);

      if (!blocksByDay[day]) {
        blocksByDay[day] = [];
      }
      blocksByDay[day].push({ slotKey, day, hourRow, rowSpan, activities: slotActivities });
    });

    const result = [];

    Object.values(blocksByDay).forEach((dayBlocks) => {
      const sorted = [...dayBlocks].sort((a, b) => a.hourRow - b.hourRow || b.rowSpan - a.rowSpan);
      const active = [];
      let cluster = [];
      let clusterMaxColumns = 0;

      const flushCluster = () => {
        cluster.forEach((item) => {
          item.totalColumns = clusterMaxColumns;
        });
        cluster = [];
        clusterMaxColumns = 0;
      };

      sorted.forEach((block) => {
        for (let i = active.length - 1; i >= 0; i -= 1) {
          if (active[i].endRow <= block.hourRow) {
            active.splice(i, 1);
          }
        }
        if (!active.length && cluster.length) {
          flushCluster();
        }

        const usedColumns = new Set(active.map((item) => item.column));
        let column = 0;
        while (usedColumns.has(column)) {
          column += 1;
        }

        active.push({ endRow: block.hourRow + block.rowSpan, column });
        const item = { ...block, column };
        cluster.push(item);
        clusterMaxColumns = Math.max(clusterMaxColumns, active.length);
        result.push(item);
      });

      flushCluster();
    });

    // Un 1Q o 2Q que va sol es dibuixa a mig ample (1Q a l'esquerra, 2Q a la
    // dreta): així es veu que només ocupa aquell quadrimestre i que l'altra
    // meitat està lliure, en lloc de semblar una classe de tot el curs.
    result.forEach((item) => {
      if ((item.totalColumns || 1) !== 1 || item.activities.length !== 1) {
        return;
      }
      const lone = item.activities[0];
      const marker = getQuarterSuffix(lone.subject) || getQuarterSuffix(lone.group);
      if (marker === "1Q" || marker === "2Q") {
        item.totalColumns = 2;
        item.column = marker === "1Q" ? 0 : 1;
      }
    });

    return result;
  }, [visibleActivitiesBySlot]);

  const conflictIds = useMemo(() => conflictActivityIds(conflicts), [conflicts]);
  const conflictMessages = useMemo(() => conflictMessagesByActivity(conflicts), [conflicts]);

  const unscheduledActivities = useMemo(() => {
    return activities.filter(
      (activity) => !DAYS.includes(activity.day) || !HOURS.includes(activity.start)
    );
  }, [activities]);

  const displayedUnscheduledActivities = proposal
    ? generatedUnscheduledActivities
    : unscheduledActivities;

  async function addManualActivity(payload) {
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(`${API_URL}/scheduler/activities`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!data.ok) {
        setError(
          data.error === "validation_failed"
            ? "No es pot afegir aquí: xoca amb una altra activitat."
            : "No s'ha pogut afegir l'activitat."
        );
        return false;
      }
      setActivities((data.activities || []).map(normalizeTimetableActivity));
      setConflicts(data.conflicts || []);
      setSuccessMessage("Activitat afegida correctament.");
      return true;
    } catch {
      setError("No s'ha pogut afegir l'activitat.");
      return false;
    }
  }

  async function deleteActivity(activityId) {
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(`${API_URL}/scheduler/activities/${activityId}`, { method: "DELETE" });
      const data = await response.json();
      if (!data.ok) {
        setError("No s'ha pogut eliminar l'activitat.");
        return;
      }
      setActivities((data.activities || []).map(normalizeTimetableActivity));
      setConflicts(data.conflicts || []);
      setSuccessMessage("Activitat eliminada.");
    } catch {
      setError("No s'ha pogut eliminar l'activitat.");
    }
  }

  // Afegeix una hora manual (p.ex. Tutoria, Coordinació) a la casella buida
  // del calendari on es fa doble clic. Cal tenir un grup seleccionat, ja que
  // aquesta hora s'assigna a l'horari d'un grup concret.
  function handleAddManualActivityAt(day, start) {
    if (!selectedGroup) {
      setError("Selecciona primer un grup al calendari per afegir-hi una hora manual (p.ex. Tutoria).");
      return;
    }
    const subject = window.prompt("Nom de l'activitat (p.ex. Tutoria):", "Tutoria");
    if (!subject || !subject.trim()) {
      return;
    }
    // L'hora de tutoria s'assigna al tutor/a del grup perquè aparegui al seu
    // horari de professor i a l'exportació.
    const groupTutor = isTutoriaSubject(subject)
      ? (groups.find((group) => group.name === selectedGroup)?.tutor || "")
      : "";
    const teacher = window.prompt("Professor/a responsable:", groupTutor) || "";
    const durationInput = window.prompt("Durada en blocs de 30 min (2 = 1 hora):", "2");
    const duration = parseInt(durationInput, 10);
    addManualActivity({
      subject: subject.trim(),
      day,
      start,
      duration: Number.isFinite(duration) && duration > 0 ? duration : 2,
      teacher: teacher.trim(),
      group: selectedGroup,
      room: "",
    });
  }

  async function assignLunchBreaks({ silent = false } = {}) {
    if (!silent) {
      setError("");
      setSuccessMessage("");
    }
    try {
      const response = await fetch(`${API_URL}/scheduler/lunch-breaks/assign`, { method: "POST" });
      const data = await response.json();
      if (!data.ok) {
        setError("No s'han pogut assignar les hores de dinar.");
        return;
      }
      setActivities((data.activities || []).map(normalizeTimetableActivity));
      setConflicts(data.conflicts || []);
      const addedCount = data.added?.length || 0;
      const skippedCount = data.skipped_no_slot?.length || 0;
      // Els professors sense franja lliure entre 12h i 16h són un problema
      // real d'horari: s'avisa sempre, encara que la crida sigui automàtica.
      if (skippedCount > 0) {
        setError(
          `${skippedCount} professor(s) amb classe matí i tarda no tenen cap franja lliure entre les 12h i les 16h per dinar.`
        );
      } else if (!silent) {
        setSuccessMessage(`S'han afegit ${addedCount} hores de dinar.`);
      }
    } catch {
      setError("No s'han pogut assignar les hores de dinar.");
    }
  }

  async function assignCenterAndCoordinationHours({ silent = false } = {}) {
    if (!silent) {
      setError("");
      setSuccessMessage("");
    }
    try {
      const response = await fetch(`${API_URL}/scheduler/center-coordination-hours/assign`, { method: "POST" });
      const data = await response.json();
      if (!data.ok) {
        if (!silent) setError("No s'han pogut assignar les hores de centre/coordinació.");
        return;
      }
      setActivities((data.activities || []).map(normalizeTimetableActivity));
      setConflicts(data.conflicts || []);
      const addedCount = (data.added_meetings?.length || 0) + (data.added_hours?.length || 0);
      const pendingCenterCoordination = (data.skipped_no_slot || []).filter((item) => {
        const subject = String(item.subject || "");
        return (
          (Number(item.pending_blocks) > 0
            && ["Hores de centre", "Coordinació", "Tutoria"].includes(subject)) ||
          (item.reason === "no_common_slot" && subject.startsWith("Coordinació"))
        );
      });
      const pendingTeachers = [...new Set(
        pendingCenterCoordination.flatMap((item) => [
          ...(item.teacher ? [item.teacher] : []),
          ...(Array.isArray(item.teachers) ? item.teachers : []),
        ])
      )];
      if (pendingCenterCoordination.length > 0) {
        const affected = pendingTeachers.length
          ? ` a ${pendingTeachers.length} professor(s): ${pendingTeachers.join(", ")}`
          : "";
        setError(
          `No s'han pogut col·locar totes les hores de centre/coordinació o les tutories${affected}.`
        );
      } else if (!silent) {
        setSuccessMessage(`S'han afegit ${addedCount} hores de centre/coordinació i tutoria.`);
      }
    } catch {
      if (!silent) setError("No s'han pogut assignar les hores de centre/coordinació.");
    }
  }

  async function toggleGroupBreak(day) {
    if (!selectedGroup) {
      return;
    }
    setIsTogglingBreak(true);
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(`${API_URL}/scheduler/breaks/toggle`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group: selectedGroup, day }),
      });
      const data = await response.json();
      if (!data.ok) {
        setError(
          data.error === "no_free_slot"
            ? `No hi ha cap franja lliure per al descans${data.detail ? ` (${data.detail})` : ""}.`
            : "No s'ha pogut canviar el descans."
        );
        return;
      }
      setActivities((data.activities || []).map(normalizeTimetableActivity));
      setConflicts(data.conflicts || []);
      await loadGroupRestrictions(selectedGroup);
    } catch {
      setError("No s'ha pogut canviar el descans.");
    } finally {
      setIsTogglingBreak(false);
    }
  }

  async function fetchSuggestions(activityId) {
    if (!proposal?.id) return;
    setSuggestionsByActivity((prev) => ({ ...prev, [activityId]: { loading: true, slots: [] } }));
    try {
      const response = await fetch(
        `${API_URL}/scheduler/proposal/${proposal.id}/activity/${activityId}/suggestions`
      );
      const data = await response.json();
      setSuggestionsByActivity((prev) => ({
        ...prev,
        [activityId]: { loading: false, slots: data.suggested_slots || [] },
      }));
    } catch (err) {
      setSuggestionsByActivity((prev) => ({ ...prev, [activityId]: { loading: false, slots: [] } }));
    }
  }

  // Opcions per ubicar una classe pendent movent-ne 1 o 2 d'altres.
  async function fetchRoomOptions(activityId) {
    if (!proposal?.id) return;
    setRoomOptionsByActivity((prev) => ({ ...prev, [activityId]: { loading: true, options: [] } }));
    try {
      const response = await fetch(`${API_URL}/scheduler/proposal/${proposal.id}/activity/${activityId}/make-room`);
      const data = await response.json();
      setRoomOptionsByActivity((prev) => ({ ...prev, [activityId]: { loading: false, options: data.options || [] } }));
    } catch {
      setRoomOptionsByActivity((prev) => ({ ...prev, [activityId]: { loading: false, options: [] } }));
    }
  }

  // Primer es mouen les classes que estorben (cadascuna es valida) i, només si tot va bé,
  // es col·loca la pendent.
  async function applyRoomOption(activityId, option) {
    for (const move of option.moves || []) {
      const moved = await moveActivity(move.activity_id, move.to.day, move.to.start);
      if (!moved) return;
    }
    await moveActivity(activityId, option.day, option.start);
    setRoomOptionsByActivity((prev) => ({ ...prev, [activityId]: undefined }));
  }

  async function moveActivity(activityId, day, start) {
    const prevActivities = activities ? activities.slice() : [];
    const prevConflicts = conflicts ? conflicts.slice() : [];
    const prevSelectedActivityId = selectedActivityId;
    setIsSaving(true);
    setError("");
    setSuccessMessage("");

    try {
      const targetUrl = proposal?.id
        ? `${API_URL}/scheduler/proposal/${proposal.id}/move`
        : `${API_URL}/scheduler/move/reflow`;

      const response = await fetch(targetUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          activity_id: activityId,
          day,
          start,
        }),
      });

      const data = await response.json();
      console.log("MOVE RESPONSE", data);

      const rawConflicts = data.conflicts || data.proposal?.conflicts || [];
      const relatedConflicts = (rawConflicts || []).filter((conf) => {
        const ids = conf.activities || conf.data?.activities || [];
        return ids.includes(activityId);
      });
      if (!response.ok || data.ok !== true) {
        setActivities(prevActivities);
        setConflicts(prevConflicts);
        setSelectedActivityId(prevSelectedActivityId);

        if (data.error === "validation_failed") {
          const reasons = (data.conflicts || []).map((c) => c.message).filter(Boolean);
          const suggestions = (data.suggested_slots || []).map((s) => `${s.day} ${s.start}`);
          let message = "El moviment no és vàlid.";
          if (reasons.length) {
            message += " " + reasons.join(" · ");
          }
          if (suggestions.length) {
            message += ` Prova: ${suggestions.join(", ")}.`;
          }
          setError(message);
        } else {
          setError(data.detail
            ? `No s'ha pogut moure l'activitat. ${data.detail}`
            : "No s'ha pogut moure l'activitat.");
        }
        return false;
      }

      const noLunch = (data.missing_lunches || []).map((m) => `${m.teacher} (${m.day})`);
      setSuccessMessage(noLunch.length ? `Moviment desat. Sense hora de dinar: ${noLunch.join(", ")}.` : "Moviment desat.");
      const nextActivities = (data.activities || data.proposal?.activities || []).map(normalizeTimetableActivity);

      if (data.proposal) {
        setProposal(data.proposal);
        setGeneratedUnscheduledActivities(data.unscheduled_activities || []);
        setGenerationStats((current) => current ? {
          ...current,
          unscheduled_activities_total: (data.unscheduled_activities || []).length,
        } : current);
      }

      setActivities(nextActivities);
      setConflicts(rawConflicts);
      setSelectedActivityId(null);
      return true;
    } catch (err) {
      setActivities(prevActivities);
      setConflicts(prevConflicts);
      setSelectedActivityId(prevSelectedActivityId);
      setError("No s'ha pogut desar el moviment.");
      return false;
    } finally {
      setIsSaving(false);
      setDraggedActivityId(null);
      setDropTarget(null);
    }
  }

  async function swapActivity(activityIdA, activityIdB) {
    if (!proposal?.id) return;
    const prevActivities = activities ? activities.slice() : [];
    const prevConflicts = conflicts ? conflicts.slice() : [];
    const prevSelectedActivityId = selectedActivityId;
    setIsSaving(true);
    setError("");
    setSuccessMessage("");

    try {
      const response = await fetch(`${API_URL}/scheduler/proposal/${proposal.id}/swap`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ activity_id_a: activityIdA, activity_id_b: activityIdB }),
      });

      const data = await response.json();
      console.log("SWAP RESPONSE", data);

      const rawConflicts = data.conflicts || data.proposal?.conflicts || [];

      if (!response.ok || data.ok !== true) {
        setActivities(prevActivities);
        setConflicts(prevConflicts);
        setSelectedActivityId(prevSelectedActivityId);

        if (data.error === "validation_failed") {
          const reasons = (data.conflicts || []).map((c) => c.message).filter(Boolean);
          let message = "L'intercanvi no és vàlid.";
          if (reasons.length) {
            message += " " + reasons.join(" · ");
          }
          setError(message);
        } else if (data.error === "activity_not_found") {
          setError("No s'ha trobat una de les dues activitats a intercanviar.");
        } else {
          setError("No s'ha pogut intercanviar les activitats.");
        }
        return;
      }

      setSuccessMessage("Activitats intercanviades.");
      const nextActivities = (data.proposal?.activities || []).map(normalizeTimetableActivity);
      setProposal(data.proposal);
      setActivities(nextActivities);
      setConflicts(rawConflicts);
      setSelectedActivityId(null);
    } catch (err) {
      setActivities(prevActivities);
      setConflicts(prevConflicts);
      setSelectedActivityId(prevSelectedActivityId);
      setError("No s'ha pogut desar l'intercanvi.");
    } finally {
      setIsSaving(false);
      setDraggedActivityId(null);
      setDropTarget(null);
    }
  }

  async function sendAssistantMessage() {
    await sendAssistantText(assistantInput);
  }

  async function sendAssistantText(rawText) {
    const text = String(rawText || "").trim();
    if (!text || isAssistantThinking) return;

    const userMessage = { role: "user", text };
    const historyForRequest = assistantMessages
      .filter((msg) => !msg.isError)
      .map((msg) => ({ role: msg.role, text: msg.text }));
    setAssistantMessages((prev) => [...prev, userMessage]);
    setAssistantInput("");
    setIsAssistantThinking(true);

    try {
      let result = await requestAssistantReply(proposal?.id || null, text, historyForRequest);

      const isStaleProposal =
        result.data.detail === "proposal_not_found" || result.data.error === "proposal_not_found";
      if (!result.ok && isStaleProposal) {
        // El proposal_store viu en memòria: si el backend s'ha reiniciat, l'id
        // que teníem pot haver deixat d'existir. Refresquem l'estat i tornem a
        // provar una vegada amb la proposta que hi ha ara mateix.
        const stateResponse = await fetch(`${API_URL}/scheduler/state`);
        const state = stateResponse.ok ? await stateResponse.json() : {};
        const currentProposal = state.proposal || null;
        if (currentProposal?.id && currentProposal.id !== proposal?.id) {
          setProposal(currentProposal);
          result = await requestAssistantReply(currentProposal.id, text, historyForRequest);
        } else if (!currentProposal?.id) {
          // La proposta ja no existeix: l'assistent treballa amb l'horari actiu.
          setProposal(null);
          result = await requestAssistantReply(null, text, historyForRequest);
        }
      }

      if (!result.ok) {
        setAssistantMessages((prev) => [
          ...prev,
          { role: "assistant", text: assistantErrorMessage(result.data), isError: true },
        ]);
        return;
      }

      setAssistantMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          text: result.data.reply,
          actions: (result.data.actions || []).map((action) => ({ ...action, status: "pending" })),
        },
      ]);
    } catch (err) {
      setAssistantMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          text: "No s'ha pogut contactar amb el backend (potser el servidor s'ha aturat o s'està reiniciant). Torna-ho a provar d'aquí uns segons.",
          isError: true,
        },
      ]);
    } finally {
      setIsAssistantThinking(false);
    }
  }

  function updateAssistantAction(actionId, patch) {
    setAssistantMessages((prev) =>
      prev.map((msg) =>
        msg.actions
          ? { ...msg, actions: msg.actions.map((action) => (action.id === actionId ? { ...action, ...patch } : action)) }
          : msg
      )
    );
  }

  async function applyAssistantAction(actionId) {
    updateAssistantAction(actionId, { status: "applying" });
    try {
      const result = await requestAssistantAction(actionId, "apply");
      if (!result.ok) {
        const detail = result.data?.detail || result.data?.error || "";
        updateAssistantAction(actionId, {
          status: "failed",
          message:
            result.data?.error === "validation_failed"
              ? "Ja no es pot aplicar: l'horari ha canviat i ara hi hauria un conflicte."
              : `No s'ha pogut aplicar. ${typeof detail === "string" ? detail : ""}`.trim(),
        });
        return;
      }
      updateAssistantAction(actionId, { status: "applied" });
      await loadData();
    } catch {
      updateAssistantAction(actionId, { status: "failed", message: "No s'ha pogut contactar amb el backend." });
    }
  }

  async function discardAssistantAction(actionId) {
    updateAssistantAction(actionId, { status: "discarded" });
    try {
      await requestAssistantAction(actionId, "discard");
    } catch {
      /* la proposta ja s'ha amagat a la interfície; no cal avisar */
    }
  }

  async function undoLastMove() {
    if (!proposal?.id) return;
    setIsSaving(true);
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(`${API_URL}/scheduler/proposal/${proposal.id}/undo`, {
        method: "POST",
      });
      const data = await response.json();

      if (!response.ok || data.ok !== true) {
        setError(data.error === "nothing_to_undo" ? "No hi ha res per desfer." : "No s'ha pogut desfer el moviment.");
        return;
      }

      setSuccessMessage("Últim moviment desfet.");
      const nextActivities = (data.proposal?.activities || []).map(normalizeTimetableActivity);
      setProposal(data.proposal);
      setActivities(nextActivities);
      setConflicts(data.proposal?.conflicts || []);
      setGeneratedUnscheduledActivities(data.unscheduled_activities || []);
      setSelectedActivityId(null);
    } catch (err) {
      setError("No s'ha pogut desfer el moviment.");
    } finally {
      setIsSaving(false);
    }
  }

  async function redoLastMove() {
    if (!proposal?.id) return;
    setIsSaving(true);
    setError("");
    setSuccessMessage("");
    try {
      const response = await fetch(`${API_URL}/scheduler/proposal/${proposal.id}/redo`, {
        method: "POST",
      });
      const data = await response.json();

      if (!response.ok || data.ok !== true) {
        setError(data.error === "nothing_to_redo" ? "No hi ha res per refer." : "No s'ha pogut refer el moviment.");
        return;
      }

      setSuccessMessage("Moviment refet.");
      const nextActivities = (data.proposal?.activities || []).map(normalizeTimetableActivity);
      setProposal(data.proposal);
      setActivities(nextActivities);
      setConflicts(data.proposal?.conflicts || []);
      setGeneratedUnscheduledActivities(data.unscheduled_activities || []);
      setSelectedActivityId(null);
    } catch (err) {
      setError("No s'ha pogut refer el moviment.");
    } finally {
      setIsSaving(false);
    }
  }

  function handleDragStart(event, activityId) {
    if (event?.dataTransfer) {
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", String(activityId));
    }
    setDraggedActivityId(activityId);
  }

  function getDraggedActivityId(event) {
    const dataId = event?.dataTransfer?.getData("text/plain");
    if (dataId) {
      const parsed = Number(dataId);
      return Number.isNaN(parsed) ? null : parsed;
    }

    // fallback: some browsers/environments may lose dataTransfer during drag
    return draggedActivityId || null;
  }

  function getQuarterSuffix(value) {
    const text = String(value || "").trim();
    const match = text.match(/(?:\s|^)(1Q|2Q)$/i);
    return match ? match[1].toUpperCase() : null;
  }

  function getSubjectBaseName(value) {
    const text = String(value || "").trim();
    return text.replace(/(?:\s|^)(1Q|2Q)$/i, "").replace(/\s+/g, " ").trim().toLowerCase();
  }

  function canShareSlotWithQuarter(existingActivity, candidateActivity) {
    if (!existingActivity || !candidateActivity) {
      return false;
    }

    if (!groupsOverlap(existingActivity.group, candidateActivity.group)) {
      return false;
    }

    // Consider subject suffixes first, then group suffixes (match backend logic)
    const existingSuffix = getQuarterSuffix(existingActivity.subject) || getQuarterSuffix(existingActivity.group);
    const candidateSuffix = getQuarterSuffix(candidateActivity.subject) || getQuarterSuffix(candidateActivity.group);

    const existingBase = getSubjectBaseName(existingActivity.subject);
    const candidateBase = getSubjectBaseName(candidateActivity.subject);

    return Boolean(
      existingSuffix
        && candidateSuffix
        && existingSuffix !== candidateSuffix
        && existingBase
        && candidateBase
        && existingBase === candidateBase
    );
  }

  function checkSlotAvailability(activityId, day, start) {
    // find candidate in active activities or in unscheduled/generated lists
    const activity = activities.find((item) => item.id === activityId)
      || generatedUnscheduledActivities.find((item) => item.id === activityId)
      || unscheduledActivities.find((item) => item.id === activityId);
    if (!activity) {
      return { valid: true };
    }

    // build the slot activities from the full `activities` list (not the filtered view)
    const slotActivities = (activities || []).filter(
      (a) => String(a.day) === String(day) && String(a.start) === String(start)
    );
    const sameGroupActivities = slotActivities.filter(
      (item) => groupsOverlap(item.group, activity.group)
    );

    if (!sameGroupActivities.length) {
      return { valid: true };
    }

    if (sameGroupActivities.length > 1) {
      return { valid: false, message: "Hi ha més d'una activitat en aquesta franja per al mateix grup." };
    }

    const existing = sameGroupActivities[0];
    if (existing.id === activityId) {
      return { valid: true };
    }

    if (canShareSlotWithQuarter(existing, activity)) {
      return { valid: true };
    }

    return {
      valid: false,
      message: "No es pot col·locar una altra assignatura diferent en aquesta franja per al mateix grup.",
    };
  }

  function canMoveActivityToSlot(activityId, day, start) {
    const result = checkSlotAvailability(activityId, day, start);
    if (!result.valid) {
      setError(result.message);
      alert(result.message);
      return false;
    }
    return true;
  }

  async function loadActivityExplanation(activityId) {
    setIsLoadingExplanation(true);
    setExplanationError("");

    try {
      const response = await fetch(`${API_URL}/schedule/activity/${activityId}/explanation`);
      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "No s'ha pogut carregar l'explicació.");
      }

      setSelectedExplanation(data);
      setSelectedActivityId(activityId);
    } catch (err) {
      setSelectedExplanation(null);
      setExplanationError(err.message || "No s'ha pogut carregar l'explicació.");
    } finally {
      setIsLoadingExplanation(false);
    }
  }

  function handleDragOver(event, day, start) {
    event.preventDefault();
    const key = `${day}-${start}`;
    if (dropTarget !== key) {
      setDropTarget(key);
    }

    const activityId = draggedActivityId;
    if (activityId === null || activityId === undefined) {
      setDropPreviewValid(true);
      return;
    }

    // Una franja ocupada es pot resoldre amb reordenació al servidor.
    const occupyingActivities = (activities || []).filter(
      (a) => String(a.day) === String(day) && String(a.start) === String(start) && a.id !== activityId
    );
    if (occupyingActivities.length > 0) {
      setDropPreviewValid(true);
      return;
    }

    const result = checkSlotAvailability(activityId, day, start);
    setDropPreviewValid(result.valid);
  }

  function handleDrop(event, day, start) {
    event.preventDefault();
    setDropPreviewValid(true);

    // Prefer dataTransfer id but fallback to draggedActivityId state
    const transferId = event?.dataTransfer?.getData("text/plain");
    let activityId = null;
    if (transferId) {
      const parsed = Number(transferId);
      activityId = Number.isNaN(parsed) ? null : parsed;
    }

    if (activityId === null) {
      // fallback to React state if transfer data missing
      activityId = draggedActivityId || null;
    }

    if (activityId === null || Number.isNaN(activityId)) {
      // nothing to do; clear transient highlights
      setDropTarget(null);
      setDraggedActivityId(null);
      return;
    }

    // The server performs the move and reflows any activity occupying the
    // destination, including chained displacements when needed.
    moveActivity(activityId, day, start);
  }

  // Doble clic sobre una activitat -> popup amb la info b\u00e0sica i les
  // restriccions pr\u00f2pies de l'assignaci\u00f3 (dia/hora fixa, m\u00e0xim de dies).
  function openActivityRestrictionPopup(activity) {
    const match = teachingAssignments.find(
      (a) => a.teacher === activity.teacher && a.subject === activity.subject && a.group === activity.group
    );
    if (!match) {
      setError("No s'ha trobat cap assignació d'aquesta activitat a Dades acadèmiques.");
      return;
    }
    setActivityRestrictionDraft({
      id: match.id,
      subject: match.subject || "",
      teacher: match.teacher || "",
      group: match.group || "",
      weekly_hours: match.weekly_hours,
      max_session_days: match.max_session_days || "",
      fixed_day: match.fixed_day || "",
      fixed_start: match.fixed_start || "",
    });
  }

  async function saveActivityRestrictionPopup() {
    if (!activityRestrictionDraft) return;
    setIsSavingActivityRestriction(true);
    setError("");
    setSuccessMessage("");
    try {
      const res = await apiJson("PATCH", `/academic-data/assignments/${encodeURIComponent(activityRestrictionDraft.id)}`, {
        max_session_days: activityRestrictionDraft.max_session_days,
        fixed_day: activityRestrictionDraft.fixed_day,
        fixed_start: activityRestrictionDraft.fixed_start,
      });
      if (!res.ok) {
        setError(res.data?.detail || "No s'han pogut desar les restriccions.");
        return;
      }
      await refreshAcademicLists();
      setSuccessMessage("Restriccions desades.");
      setActivityRestrictionDraft(null);
    } catch (err) {
      setError("No s'han pogut desar les restriccions.");
    } finally {
      setIsSavingActivityRestriction(false);
    }
  }

  function renderActivity(activity, pairSlots = 0) {
    // Quan un 1Q i un 2Q comparteixen franja, cada targeta fa la seva durada
    // (p.ex. 3 h i 4 h) i no s'estiren a la mateixa alçada.
    const pairQuarter = pairSlots ? getQuarterSuffix(activity.subject) || getQuarterSuffix(activity.group) : null;
    const pairStyle = pairSlots
      ? {
          gridRow: `1 / span ${Math.max(1, Math.min(Number(activity.duration) || 1, pairSlots))}`,
          gridColumn: pairQuarter === "2Q" ? 2 : 1,
          minHeight: 0,
        }
      : null;
    const hasConflict = conflictIds.has(activity.id);
    const conflictReasons = conflictMessages.get(activity.id) || [];
    const isSelected = selectedActivityId === activity.id;
    const normalizedSubject = (activity.subject || "").trim().toLowerCase();
    const isSyntheticBreak = Boolean(activity.isSyntheticBreak);
    const isBreakOrCoordination = normalizedSubject === "descans" || normalizedSubject === "coordinació" || normalizedSubject === "coordinacio" || normalizedSubject.startsWith("coordinació conjunta") || isNonLectiveTutoriaActivity(activity);
    const groupColor = !hasConflict && !isBreakOrCoordination ? getGroupColor(activity.group) : null;

    return (
      <article
        key={activity.id}
        className={[
          "activity-card",
          hasConflict ? "activity-card--conflict" : "",
          isSelected ? "activity-card--selected" : "",
          isBreakOrCoordination ? "activity-card--break" : "",
        ].filter(Boolean).join(" ")}
        draggable={!isSyntheticBreak}
        title={hasConflict ? conflictReasons.join("\n") : undefined}
        style={
          groupColor || pairStyle
            ? {
                ...(groupColor ? { background: groupColor.background, borderColor: groupColor.border } : null),
                ...(pairStyle || null),
              }
            : undefined
        }
        onClick={() => setSelectedActivityId(activity.id)}
        onDoubleClick={() => {
          if (!isSyntheticBreak) {
            openActivityRestrictionPopup(activity);
          }
        }}
        onDragStart={(event) => {
          if (!isSyntheticBreak) {
            handleDragStart(event, activity.id);
          }
        }}
        onDragEnd={() => {
          setDraggedActivityId(null);
          setDropTarget(null);
          setDropPreviewValid(true);
        }}
      >
        <strong>{activity.subject}</strong>
        {(() => {
          const marker = getQuarterSuffix(activity.subject) || getQuarterSuffix(activity.group);
          return marker ? <span className="activity-quarter-badge">{marker}</span> : null;
        })()}
        <span>{activity.teacher}</span>
        <small>
          {activity.group}
          {activity.room ? ` · ${activity.room}` : ""}
        </small>
        <small className="activity-duration">
          {(Number(activity.duration || 1) / 2).toLocaleString("ca-ES", { maximumFractionDigits: 1 })} h
        </small>
        {hasConflict && conflictReasons.length > 0 ? (
          <small className="activity-conflict-reason">⚠️ {conflictReasons[0]}</small>
        ) : null}
        {!isSyntheticBreak ? (
          <div style={{ display: "flex", gap: 4 }}>
            <button
              type="button"
              className="activity-info-button"
              onMouseDown={(event) => {
                event.preventDefault();
                event.stopPropagation();
              }}
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                loadActivityExplanation(activity.id);
              }}
            >
              Info
            </button>
            {isBreakOrCoordination ? (
              <button
                type="button"
                className="activity-info-button"
                onMouseDown={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                }}
                onClick={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  deleteActivity(activity.id);
                }}
              >
                Elimina
              </button>
            ) : null}
          </div>
        ) : null}
      </article>
    );
  }

  function updateAvailabilitySelection(slotKey, event, draft, setDraft, field = "preferred_availability", anchor = availabilitySelectionAnchor, setAnchor = setAvailabilitySelectionAnchor) {
    event.preventDefault();
    event.stopPropagation();

    const currentSlots = new Set(draft[field] || []);
    if (event.shiftKey && anchor) {
      getAvailabilitySelectionRange(anchor, slotKey).forEach((slot) => currentSlots.add(slot));
    } else {
      if (currentSlots.has(slotKey)) {
        currentSlots.delete(slotKey);
      } else {
        currentSlots.add(slotKey);
      }
      setAnchor(slotKey);
    }

    setDraft({
      ...draft,
      [field]: Array.from(currentSlots).sort(),
    });
  }

  function applyAvailabilityPreset(preset, draft, setDraft, field = "preferred_availability", setAnchor = setAvailabilitySelectionAnchor) {
    const slotKeys = DAYS.flatMap((day) => HOURS.map((hour) => `${day}-${hour}`));
    const presetSlots = (() => {
      if (preset === "matí") {
        return slotKeys.filter((slotKey) => HOURS.indexOf(slotKey.split("-")[1]) < 8);
      }
      if (preset === "tarda") {
        return slotKeys.filter((slotKey) => HOURS.indexOf(slotKey.split("-")[1]) >= 8);
      }
      if (preset === "dia-complet") {
        return slotKeys;
      }
      return [];
    })();

    setDraft({
      ...draft,
      [field]: presetSlots,
    });
    setAnchor(null);
  }

  function clearAvailabilitySelection(draft, setDraft, field = "preferred_availability", setAnchor = setAvailabilitySelectionAnchor) {
    setDraft({
      ...draft,
      [field]: [],
    });
    setAnchor(null);
  }

  // Fase 1 (edició web de dades acadèmiques): botons ràpids que marquen en
  // bloc franges com a "no disponibles", reutilitzant la graella clicable
  // que ja existeix. No cal cap canvi al motor: segueix sent la mateixa
  // llista `unavailable_slots` que ja consumeix el generador.
  // Un dia està "bloquejat" quan totes les seves hores són no disponibles.
  function isDayFullyBlocked(draft, day, field = "unavailable_slots") {
    const slots = new Set(draft[field] || []);
    return HOURS.every((hour) => slots.has(`${day}-${hour}`));
  }

  function toggleDayAvailability(day, draft, setDraft, field = "unavailable_slots") {
    const slots = new Set(draft[field] || []);
    const blocked = isDayFullyBlocked(draft, day, field);
    HOURS.forEach((hour) => (blocked ? slots.delete(`${day}-${hour}`) : slots.add(`${day}-${hour}`)));
    setDraft({ ...draft, [field]: Array.from(slots).sort() });
    setUnavailableSelectionAnchor(null);
  }

  function applyUnavailablePreset(preset, draft, setDraft, field = "unavailable_slots", setAnchor = setUnavailableSelectionAnchor) {
    const hourIndex = (hour) => HOURS.indexOf(hour);
    const matchers = {
      "no-abans-10": (hour) => hourIndex(hour) < hourIndex("10:00"),
      "no-abans-15": (hour) => hourIndex(hour) < hourIndex("15:00"),
      "no-despres-17": (hour) => hourIndex(hour) >= hourIndex("17:00"),
      "entre-10-14": (hour) => hourIndex(hour) >= hourIndex("10:00") && hourIndex(hour) < hourIndex("14:00"),
      "nomes-matins": (hour) => hourIndex(hour) >= 8,
      "nomes-tardes": (hour) => hourIndex(hour) < 8,
    };
    const matcher = matchers[preset];
    if (!matcher) return;

    const currentSlots = new Set(draft[field] || []);
    DAYS.forEach((day) => {
      HOURS.forEach((hour) => {
        if (matcher(hour)) {
          currentSlots.add(`${day}-${hour}`);
        }
      });
    });

    setDraft({ ...draft, [field]: Array.from(currentSlots).sort() });
    setAnchor(null);
  }

  function getCurrentEntityOptions() {
    if (timetableView === "teacher") {
      return teachers;
    }
    if (timetableView === "group") {
      return groups;
    }
    if (timetableView === "room") {
      return rooms;
    }
    return [];
  }

  function getEntityLabel() {
    if (timetableView === "teacher") return "Professor";
    if (timetableView === "group") return "Grup";
    if (timetableView === "room") return "Aula";
    return "Entitat";
  }

  // Generic API helpers for academic CRUD
  async function apiJson(method, path, body) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(`${API_URL}${path}`, opts);
    const data = await resp.json().catch(() => ({}));
    return { ok: resp.ok, status: resp.status, data };
  }

  async function createTeacher(payload) {
    return apiJson("POST", "/academic-data/teachers", payload);
  }

  async function updateTeacher(name, payload) {
    return apiJson("PATCH", `/academic-data/teachers/${encodeURIComponent(name)}`, payload);
  }

  async function deleteTeacher(name) {
    return apiJson("DELETE", `/academic-data/teachers/${encodeURIComponent(name)}`);
  }

  async function refreshAcademicLists() {
    await loadAcademicSummary();
    await loadTimetableEntities();
  }

  // Fase 2: taula editable tipus Excel per a Assignatures. Reutilitza
  // exactament els mateixos endpoints CRUD que ja fa servir la vista
  // clàssica (/academic-data/assignments, /academic-data/subjects) — cap
  // canvi al backend ni al model de dades.
  function openSpreadsheetView() {
    const rows = teachingAssignments.map((a) => ({
      id: a.id,
      teacher: a.teacher || "",
      subject: a.subject || "",
      group: a.group || "",
      weekly_hours: typeof a.weekly_hours === "number" ? a.weekly_hours : parseFloat(a.weekly_hours) || 0,
      allowed_session_lengths: formatSessionLengths(a.allowed_session_lengths),
      preferred_room: a.preferred_room || "",
      max_session_days: a.max_session_days || "",
      fixed_day: a.fixed_day || "",
      fixed_start: a.fixed_start || "",
      consecutive_group: resolveConsecutiveGroupValue(a.consecutive_group, a.group, teachingAssignments),
      notes: a.notes || "",
    }));
    setSpreadsheetRows(rows);
    setSpreadsheetOriginalRows(rows);
    setUseSpreadsheetView(true);
  }

  async function saveSpreadsheetRows() {
    setIsSavingSpreadsheet(true);
    setError("");
    setSuccessMessage("");
    try {
      const originalById = new Map(spreadsheetOriginalRows.filter((r) => r.id).map((r) => [r.id, r]));
      const currentIds = new Set(spreadsheetRows.filter((r) => r.id).map((r) => r.id));

      // Files noves: sense id, i amb almenys assignatura+grup+professor omplerts.
      const newRows = spreadsheetRows.filter(
        (r) => !r.id && (r.subject || r.teacher || r.group)
      );

      // Files modificades: id existent i algun camp diferent de l'original.
      const changedRows = spreadsheetRows.filter((r) => {
        if (!r.id) return false;
        const original = originalById.get(r.id);
        if (!original) return false;
        return ASSIGNMENT_SHEET_COLUMNS.some((col) => (original[col.id] ?? "") !== (r[col.id] ?? ""));
      });

      // Files esborrades: eren a l'original i ja no hi són a la taula actual.
      const deletedIds = spreadsheetOriginalRows.filter((r) => r.id && !currentIds.has(r.id)).map((r) => r.id);

      const existingSubjectNames = new Set(academicSubjects.map((s) => s.name));
      const errors = [];

      async function ensureSubjectExists(subjectName) {
        if (!subjectName || existingSubjectNames.has(subjectName)) return;
        const res = await apiJson("POST", "/academic-data/subjects", { name: subjectName });
        if (res.ok) {
          existingSubjectNames.add(subjectName);
        }
      }

      for (const row of newRows) {
        await ensureSubjectExists(row.subject);
        const res = await apiJson("POST", "/academic-data/assignments", {
          teacher: row.teacher,
          subject: row.subject,
          group: row.group,
          weekly_hours: row.weekly_hours,
          allowed_session_lengths: parseSessionLengths(String(row.allowed_session_lengths || "")),
          preferred_room: row.preferred_room,
          notes: row.notes,
          fixed_day: row.fixed_day,
          fixed_start: row.fixed_start,
          max_session_days: row.max_session_days,
          consecutive_group: row.consecutive_group,
        });
        if (!res.ok) errors.push(`${row.subject || "(nova fila)"}: ${res.data?.detail || "error en crear"}`);
      }

      for (const row of changedRows) {
        await ensureSubjectExists(row.subject);
        const res = await apiJson("PATCH", `/academic-data/assignments/${encodeURIComponent(row.id)}`, {
          teacher: row.teacher,
          subject: row.subject,
          group: row.group,
          weekly_hours: row.weekly_hours,
          allowed_session_lengths: parseSessionLengths(String(row.allowed_session_lengths || "")),
          preferred_room: row.preferred_room,
          notes: row.notes,
          fixed_day: row.fixed_day,
          fixed_start: row.fixed_start,
          max_session_days: row.max_session_days,
          consecutive_group: row.consecutive_group,
        });
        if (!res.ok) errors.push(`${row.subject || row.id}: ${res.data?.detail || "error en desar"}`);
      }

      for (const id of deletedIds) {
        const res = await apiJson("DELETE", `/academic-data/assignments/${encodeURIComponent(id)}`);
        if (!res.ok) errors.push(`Esborrar ${id}: ${res.data?.detail || "error"}`);
      }

      await refreshAcademicLists();

      if (errors.length > 0) {
        setError(`Alguns canvis no s'han pogut desar: ${errors.join(" · ")}`);
      } else {
        setSuccessMessage(
          `Desat: ${newRows.length} noves, ${changedRows.length} modificades, ${deletedIds.length} esborrades.`
        );
        setUseSpreadsheetView(false);
      }
    } catch (err) {
      setError("No s'han pogut desar tots els canvis de la taula.");
    } finally {
      setIsSavingSpreadsheet(false);
    }
  }

  // Fase 3: la mateixa idea de taula editable, generalitzada per a
  // Professors / Grups / Aules (identificats per "name", no per "id").
  // Reaprofita els mateixos endpoints CRUD que ja feia servir cada vista
  // clàssica.
  const ENTITY_SHEET_CONFIG = {
    teachers: {
      columns: TEACHER_SHEET_COLUMNS,
      source: () => teachers,
      normalize: (t) => ({
        name: t.name || "",
        active: t.active !== false,
        dedication_pct: t.dedication_pct ?? "",
        dni: t.dni || "",
        center_hours: t.center_hours ?? "",
        coordination_name: t.coordination_name || "",
        coordination_hours: t.coordination_hours ?? "",
        max_days: t.max_days ?? "",
        max_attendance_days: t.max_attendance_days ?? "",
        split_shift: t.split_shift === true,
        tutor_of: t.tutor_of || "",
      }),
      create: (row) => apiJson("POST", "/academic-data/teachers", {
        name: row.name,
        active: row.active !== false,
        dedication_pct: row.dedication_pct === "" || row.dedication_pct === null || row.dedication_pct === undefined ? 0 : Number(row.dedication_pct),
        dni: row.dni || "",
        center_hours: row.center_hours === "" ? null : Number(row.center_hours),
        coordination_name: row.coordination_name || "",
        coordination_hours: row.coordination_hours === "" ? null : Number(row.coordination_hours),
        max_days: row.max_days === "" || row.max_days === null ? 0 : Math.round(Number(row.max_days)),
        max_attendance_days: row.max_attendance_days === "" || row.max_attendance_days === null || row.max_attendance_days === undefined ? 0 : Math.round(Number(row.max_attendance_days)),
        split_shift: row.split_shift === true,
      }),
      update: (name, row) => apiJson("PATCH", `/academic-data/teachers/${encodeURIComponent(name)}`, {
        active: row.active !== false,
        dedication_pct: row.dedication_pct === "" || row.dedication_pct === null || row.dedication_pct === undefined ? 0 : Number(row.dedication_pct),
        dni: row.dni || "",
        center_hours: row.center_hours === "" ? null : Number(row.center_hours),
        coordination_name: row.coordination_name || "",
        coordination_hours: row.coordination_hours === "" ? null : Number(row.coordination_hours),
        // 0 = sense límit: així buidar la casella també esborra el valor desat.
        max_days: row.max_days === "" || row.max_days === null ? 0 : Math.round(Number(row.max_days)),
        max_attendance_days: row.max_attendance_days === "" || row.max_attendance_days === null || row.max_attendance_days === undefined ? 0 : Math.round(Number(row.max_attendance_days)),
        split_shift: row.split_shift === true,
      }),
      remove: (name) => apiJson("DELETE", `/academic-data/teachers/${encodeURIComponent(name)}`),
    },
    groups: {
      columns: GROUP_SHEET_COLUMNS,
      source: () => groups,
      normalize: (g) => ({ name: g.name || "", tutor: g.tutor || "" }),
      create: (row) => apiJson("POST", "/academic-data/groups", { name: row.name, tutor: row.tutor }),
      update: (name, row) => apiJson("PATCH", `/academic-data/groups/${encodeURIComponent(name)}`, { tutor: row.tutor }),
      remove: (name) => apiJson("DELETE", `/academic-data/groups/${encodeURIComponent(name)}`),
    },
    rooms: {
      columns: ROOM_SHEET_COLUMNS,
      source: () => rooms,
      normalize: (r) => ({ name: r.name || "", capacity: typeof r.capacity === "number" ? r.capacity : parseFloat(r.capacity) || 0 }),
      create: (row) => apiJson("POST", "/academic-data/rooms", { name: row.name, capacity: Math.round(row.capacity || 0) }),
      update: (name, row) => apiJson("PATCH", `/academic-data/rooms/${encodeURIComponent(name)}`, { capacity: Math.round(row.capacity || 0) }),
      remove: (name) => apiJson("DELETE", `/academic-data/rooms/${encodeURIComponent(name)}`),
    },
    coordination: {
      columns: COORDINATION_SHEET_COLUMNS,
      source: () => coordinationMeetings,
      normalize: (m) => ({
        name: m.name || "",
        active: m.active !== false,
        coordinator: m.coordinator || "",
        participants: Array.isArray(m.participants) ? m.participants.join(", ") : m.participants || "",
        hours: m.hours ?? 1,
        preferred_day: m.preferred_day || "",
        window_start: m.window_start || "",
        window_end: m.window_end || "",
        series: m.series || "",
      }),
      create: (row) => apiJson("POST", "/academic-data/coordination-meetings", coordinationPayload(row)),
      update: (name, row) => apiJson("PATCH", `/academic-data/coordination-meetings/${encodeURIComponent(name)}`, coordinationPayload(row)),
      remove: (name) => apiJson("DELETE", `/academic-data/coordination-meetings/${encodeURIComponent(name)}`),
    },
  };

  function openEntitySheet(entityKey) {
    const config = ENTITY_SHEET_CONFIG[entityKey];
    const rows = config.source().map(config.normalize);
    setEntitySheetRows((prev) => ({ ...prev, [entityKey]: rows }));
    setEntitySheetOriginal((prev) => ({ ...prev, [entityKey]: rows }));
    setEntitySheetOpen((prev) => ({ ...prev, [entityKey]: true }));
  }

  async function saveEntitySheet(entityKey) {
    const config = ENTITY_SHEET_CONFIG[entityKey];
    const rows = entitySheetRows[entityKey];
    const originalRows = entitySheetOriginal[entityKey];

    setIsSavingEntitySheet((prev) => ({ ...prev, [entityKey]: true }));
    setError("");
    setSuccessMessage("");
    try {
      const originalByName = new Map(originalRows.filter((r) => r.name).map((r) => [r.name, r]));
      const currentNames = new Set(rows.filter((r) => r.name).map((r) => r.name));

      const newRows = rows.filter((r) => r.name && !originalByName.has(r.name));
      const changedRows = rows.filter((r) => {
        if (!r.name || !originalByName.has(r.name)) return false;
        const original = originalByName.get(r.name);
        return config.columns.some((col) => (original[col.id] ?? "") !== (r[col.id] ?? ""));
      });
      const deletedNames = originalRows.filter((r) => r.name && !currentNames.has(r.name)).map((r) => r.name);

      const errors = [];

      for (const row of newRows) {
        const res = await config.create(row);
        if (!res.ok) errors.push(`${row.name}: ${res.data?.detail || "error en crear"}`);
      }
      for (const row of changedRows) {
        const res = await config.update(row.name, row);
        if (!res.ok) errors.push(`${row.name}: ${res.data?.detail || "error en desar"}`);
      }
      for (const name of deletedNames) {
        const res = await config.remove(name);
        if (!res.ok) errors.push(`Esborrar ${name}: ${res.data?.detail || "error"}`);
      }

      await refreshAcademicLists();

      if (errors.length > 0) {
        setError(`Alguns canvis no s'han pogut desar: ${errors.join(" · ")}`);
      } else {
        setSuccessMessage(
          `Desat: ${newRows.length} noves, ${changedRows.length} modificades, ${deletedNames.length} esborrades.`
        );
        setEntitySheetOpen((prev) => ({ ...prev, [entityKey]: false }));
      }
    } catch (err) {
      setError("No s'han pogut desar tots els canvis de la taula.");
    } finally {
      setIsSavingEntitySheet((prev) => ({ ...prev, [entityKey]: false }));
    }
  }

  // More CRUD helpers
  async function createGroup(payload) {
    return apiJson("POST", "/academic-data/groups", payload);
  }
  async function updateGroup(name, payload) {
    return apiJson("PATCH", `/academic-data/groups/${encodeURIComponent(name)}`, payload);
  }
  async function deleteGroup(name) {
    return apiJson("DELETE", `/academic-data/groups/${encodeURIComponent(name)}`);
  }

  async function createSubject(payload) {
    return apiJson("POST", "/academic-data/subjects", payload);
  }
  async function updateSubject(name, payload) {
    return apiJson("PATCH", `/academic-data/subjects/${encodeURIComponent(name)}`, payload);
  }
  async function deleteSubject(name) {
    return apiJson("DELETE", `/academic-data/subjects/${encodeURIComponent(name)}`);
  }

  async function createRoom(payload) {
    return apiJson("POST", "/academic-data/rooms", payload);
  }
  async function updateRoom(name, payload) {
    return apiJson("PATCH", `/academic-data/rooms/${encodeURIComponent(name)}`, payload);
  }
  async function deleteRoom(name) {
    return apiJson("DELETE", `/academic-data/rooms/${encodeURIComponent(name)}`);
  }

  async function createAssignment(payload) {
    return apiJson("POST", "/academic-data/assignments", payload);
  }
  async function updateAssignment(id, payload) {
    return apiJson("PATCH", `/academic-data/assignments/${encodeURIComponent(id)}`, payload);
  }
  async function deleteAssignment(id) {
    return apiJson("DELETE", `/academic-data/assignments/${encodeURIComponent(id)}`);
  }

  async function splitMergedAssignment(id) {
    return apiJson("POST", `/academic-data/assignments/${encodeURIComponent(id)}/split`);
  }

  const renderGroupRestrictionsPanel = () => (
    <section id="group-restrictions-panel" className="group-restrictions-panel">
      <h2>Restriccions de grup</h2>
      {!selectedGroup ? (
        <p className="muted">Premeu «Hores / restriccions» en un grup per editar-ne les restriccions.</p>
      ) : (
        <div className="restriction-editor">
          <p className="muted">{selectedGroup}</p>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 12 }}>
            <label>
              Màx. hores consecutives
              <input
                type="number"
                min="0"
                value={groupRestrictionDraft.max_consecutive_hours}
                onChange={(event) => setGroupRestrictionDraft({ ...groupRestrictionDraft, max_consecutive_hours: event.target.value })}
                style={{ marginLeft: 8 }}
              />
            </label>
          </div>

          <div style={{ marginBottom: 12 }}>
            <h3>Franges no disponibles</h3>
            <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
              <label>
                Màx. dies
                <input
                  type="number"
                  min="0"
                  value={groupRestrictionDraft.max_days}
                  onChange={(event) => setGroupRestrictionDraft({ ...groupRestrictionDraft, max_days: event.target.value })}
                  style={{ marginLeft: 8, width: 70 }}
                />
              </label>
              <label>
                Hora d'inici
                <select
                  value={groupRestrictionDraft.daily_start_time || ""}
                  onChange={(event) => setGroupRestrictionDraft({ ...groupRestrictionDraft, daily_start_time: event.target.value })}
                  style={{ marginLeft: 8 }}
                >
                  <option value="">Sense límit</option>
                  {HOURS.map((hour) => (
                    <option key={hour} value={hour}>{hour}</option>
                  ))}
                </select>
              </label>
              <label>
                Hora final màx.
                <select
                  value={groupRestrictionDraft.daily_max_end_time || ""}
                  onChange={(event) => setGroupRestrictionDraft({ ...groupRestrictionDraft, daily_max_end_time: event.target.value })}
                  style={{ marginLeft: 8 }}
                >
                  <option value="">Sense límit</option>
                  {HOURS.map((hour) => (
                    <option key={hour} value={hour}>{hour}</option>
                  ))}
                </select>
              </label>
              <label>
                Màx. hores per grup
                <input
                  type="number"
                  min="0"
                  value={groupRestrictionDraft.max_hours_per_day}
                  onChange={(event) => setGroupRestrictionDraft({ ...groupRestrictionDraft, max_hours_per_day: event.target.value })}
                  style={{ marginLeft: 8, width: 70 }}
                />
              </label>
            </div>
            <details style={{ marginTop: 12 }}>
              <summary className="muted" style={{ cursor: "pointer" }}>
                Excepcions per dia (opcional) ▸
              </summary>
              <p className="muted" style={{ marginTop: 6, marginBottom: 6 }}>
                Si un dia no té valor propi, s'aplica l'hora d'inici/final general d'aquí dalt.
              </p>
              <table style={{ borderCollapse: "collapse" }}>
                <thead>
                  <tr>
                    <th></th>
                    {DAYS.map((day) => (
                      <th key={day} style={{ padding: "4px 8px", fontWeight: 600, fontSize: 13 }}>{day}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td style={{ padding: "4px 8px", fontSize: 13 }}>Inici</td>
                    {DAYS.map((day) => {
                      const dayWindows = groupRestrictionDraft.daily_windows || {};
                      const dayValue = dayWindows[day]?.start || "";
                      return (
                        <td key={day} style={{ padding: "4px 8px" }}>
                          <select
                            value={dayValue}
                            onChange={(event) => {
                              const nextWindows = { ...dayWindows };
                              const current = { ...(nextWindows[day] || {}) };
                              if (event.target.value) {
                                current.start = event.target.value;
                              } else {
                                delete current.start;
                              }
                              if (current.start || current.end) {
                                nextWindows[day] = current;
                              } else {
                                delete nextWindows[day];
                              }
                              setGroupRestrictionDraft({ ...groupRestrictionDraft, daily_windows: nextWindows });
                            }}
                          >
                            <option value="">(general)</option>
                            {HOURS.map((hour) => (
                              <option key={hour} value={hour}>{hour}</option>
                            ))}
                          </select>
                        </td>
                      );
                    })}
                  </tr>
                  <tr>
                    <td style={{ padding: "4px 8px", fontSize: 13 }}>Final</td>
                    {DAYS.map((day) => {
                      const dayWindows = groupRestrictionDraft.daily_windows || {};
                      const dayValue = dayWindows[day]?.end || "";
                      return (
                        <td key={day} style={{ padding: "4px 8px" }}>
                          <select
                            value={dayValue}
                            onChange={(event) => {
                              const nextWindows = { ...dayWindows };
                              const current = { ...(nextWindows[day] || {}) };
                              if (event.target.value) {
                                current.end = event.target.value;
                              } else {
                                delete current.end;
                              }
                              if (current.start || current.end) {
                                nextWindows[day] = current;
                              } else {
                                delete nextWindows[day];
                              }
                              setGroupRestrictionDraft({ ...groupRestrictionDraft, daily_windows: nextWindows });
                            }}
                          >
                            <option value="">(general)</option>
                            {HOURS.map((hour) => (
                              <option key={hour} value={hour}>{hour}</option>
                            ))}
                          </select>
                        </td>
                      );
                    })}
                  </tr>
                </tbody>
              </table>
            </details>
          </div>

          <div className="restriction-section">
            <h4>
              Franges concretes no disponibles (forats enmig del dia){" "}
              <span
                className="help-icon"
                title={'Per a coses que "hora d\'inici/final" no pot expressar, com un grup que té classe al matí, no té classe entre les 14:00 i les 16:00, i torna a tenir classe de 16:00 a 19:00 el mateix dia. Clic simple per marcar/desmarcar una franja no disponible. Maj + clic per seleccionar un rang.'}
              >
                ⓘ
              </span>
            </h4>
            <div className="restriction-presets">
              <button type="button" onClick={() => applyUnavailablePreset("entre-10-14", groupRestrictionDraft, setGroupRestrictionDraft, "unavailable_slots", setGroupUnavailableSelectionAnchor)}>Entre les 10:00 i les 14:00 (tots els dies)</button>
              <button
                type="button"
                className="ghost"
                onClick={() => clearAvailabilitySelection(groupRestrictionDraft, setGroupRestrictionDraft, "unavailable_slots", setGroupUnavailableSelectionAnchor)}
              >
                Neteja selecció
              </button>
            </div>
            <div className="availability-grid-wrap">
              <table className="availability-grid">
                <thead>
                  <tr>
                    <th></th>
                    {HOURS.map((hour) => (
                      <th key={hour}>{hour}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {DAYS.map((day) => (
                    <tr key={day}>
                      <td className="availability-grid-daylabel">{dayAbbr(day)}</td>
                      {HOURS.map((hour) => {
                        const slotKey = `${day}-${hour}`;
                        const isUnavailable = (groupRestrictionDraft.unavailable_slots || [])
                          .map(normalizeAvailabilitySlot)
                          .includes(slotKey);
                        const cellClass = isUnavailable
                          ? "availability-cell availability-cell--unavailable"
                          : "availability-cell";
                        return (
                          <td key={slotKey}>
                            <button
                              type="button"
                              className={cellClass}
                              onMouseDown={(event) => { event.preventDefault(); if (!event.shiftKey) setGroupUnavailableSelectionAnchor(slotKey); }}
                              onClick={(event) => updateAvailabilitySelection(slotKey, event, groupRestrictionDraft, setGroupRestrictionDraft, "unavailable_slots", groupUnavailableSelectionAnchor, setGroupUnavailableSelectionAnchor)}
                            />
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div style={{ marginTop: 12, marginBottom: 8 }}>
            <p className="muted" style={{ marginTop: 0, marginBottom: 6 }}>
              Grups als quals aplicar "Desa per a diversos grups" (per exemple, no barregis grups de matí i de tarda):
            </p>
            <div style={{ display: "flex", gap: 4, marginBottom: 6 }}>
              <button
                type="button"
                onClick={() => setBulkSaveSelectedGroups(timetableGroupOptions.map((g) => g.name))}
              >
                Selecciona tots
              </button>
              <button type="button" onClick={() => setBulkSaveSelectedGroups([])}>
                Neteja selecció
              </button>
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 16px" }}>
              {timetableGroupOptions.map((group) => (
                <label key={group.name} style={{ display: "flex", alignItems: "center", gap: 4, fontWeight: "normal" }}>
                  <input
                    type="checkbox"
                    checked={bulkSaveSelectedGroups.includes(group.name)}
                    onChange={(event) => {
                      setBulkSaveSelectedGroups((current) =>
                        event.target.checked
                          ? [...current, group.name]
                          : current.filter((name) => name !== group.name)
                      );
                    }}
                  />
                  {group.name}
                </label>
              ))}
            </div>
          </div>

          <button type="button" onClick={() => saveGroupRestrictions()} disabled={isSavingGroupRestrictions}>
            {isSavingGroupRestrictions ? "S'està desant..." : "Desa restriccions"}
          </button>
          <button
            type="button"
            onClick={saveGroupRestrictionsForAllGroups}
            disabled={isSavingGroupRestrictions || bulkSaveSelectedGroups.length === 0}
            style={{ marginLeft: 8 }}
            title="Aplica aquestes mateixes restriccions (hores màx., franges, dies...) nomes als grups marcats a dalt, sense tocar el descans propi de cadascun"
          >
            {isSavingGroupRestrictions ? "S'està desant..." : `Desa per als grups seleccionats (${bulkSaveSelectedGroups.length})`}
          </button>
        </div>
      )}
    </section>
  );

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand-block">
          <img className="brand-logo" src="/logo-emad.png" alt="Logo EMAD" />
          <div>
            <h1>EMAD · Planificació d'Horaris</h1>
            <p>
              {filteredActivities.length} activitats visibles · {conflicts.length} conflictes
            </p>
            {displayedUnscheduledActivities.length > 0 && (
              <div style={{ marginTop: 6 }}>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                    marginBottom: 4,
                    color: "#b71c1c",
                    fontWeight: 600,
                    fontSize: "0.85rem",
                  }}
                >
                  <span>⚠️ {displayedUnscheduledActivities.length} activitats sense franja</span>
                  <button
                    type="button"
                    onClick={() => document.getElementById("incidents-panel")?.scrollIntoView({ behavior: "smooth" })}
                    style={{
                      border: "none",
                      background: "none",
                      color: "#b71c1c",
                      textDecoration: "underline",
                      cursor: "pointer",
                      fontSize: "0.8rem",
                      padding: 0,
                    }}
                  >
                    veure detalls
                  </button>
                </div>
                <div
                  style={{
                    display: "flex",
                    gap: 8,
                    overflowX: "auto",
                    paddingBottom: 4,
                    maxWidth: "70vw",
                  }}
                >
                  {displayedUnscheduledActivities.map((activity, index) => (
                    <div
                      key={activity.id ?? index}
                      draggable={Boolean(activity.id)}
                      onDragStart={(event) => activity.id && handleDragStart(event, activity.id)}
                      onDragEnd={() => { setDraggedActivityId(null); setDropPreviewValid(true); }}
                      title={activity.id ? "Arrossega-la fins al calendari per col·locar-la" : undefined}
                      style={{
                        flex: "0 0 auto",
                        background: "#fdecea",
                        border: "1px solid #e53935",
                        borderRadius: 8,
                        padding: "4px 10px",
                        fontSize: "0.78rem",
                        color: "#b71c1c",
                        cursor: activity.id ? "grab" : "default",
                        whiteSpace: "nowrap",
                      }}
                    >
                      <strong>{activity.subject || "Assignatura"}</strong>
                      {activity.teacher ? ` · ${activity.teacher}` : ""}
                      {activity.group ? ` · ${activity.group}` : ""}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="topbar-actions">
          <div className="view-switch">
            <button onClick={() => setCurrentScreen("timetable")} className={currentScreen === "timetable" ? "active" : ""}>Horari</button>
            <button onClick={() => setCurrentScreen("academic")} className={currentScreen === "academic" ? "active" : ""}>Dades acadèmiques</button>
          </div>
          <input
            ref={workbookInputRef}
            type="file"
            accept=".xlsx"
            multiple
            style={{ display: "none" }}
            onChange={importAcademicWorkbook}
          />

          <input
            ref={academicSpreadsheetInputRef}
            type="file"
            accept=".xlsx"
            style={{ display: "none" }}
            onChange={onAcademicSpreadsheetSelected}
          />

          <button type="button" onClick={generateProposal} disabled={isLoading || isSaving || isGenerating}>
            {isGenerating ? "Generant..." : "Genera proposta"}
          </button>

          {proposal?.id && (
            <button
              type="button"
              onClick={acceptProposal}
              disabled={
                isAccepting
                || isGenerating
                || isSaving
                || (generationStats?.unscheduled_activities_total ?? 0) > 0
              }
              title="Accepta la proposta i convertir-la en horari actiu"
            >
              {isAccepting ? "Acceptant..." : "Accepta proposta"}
            </button>
          )}

          <button
            type="button"
            onClick={undoLastMove}
            disabled={isLoading || isSaving || isGenerating || !proposal?.id}
            title="Desfer l'últim moviment o intercanvi d'activitats"
          >
            ↩️ Desfer
          </button>

          <button
            type="button"
            onClick={redoLastMove}
            disabled={isLoading || isSaving || isGenerating || !proposal?.id}
            title="Refer el moviment desfet"
          >
            ↪️ Refer
          </button>

          <span className="topbar-spacer" />

          <button
            type="button"
            onClick={() => {
              setShowAssistantChat((prev) => !prev);
              requestAssistantStatus().then(setAssistantStatus);
            }}
            disabled={!proposal?.id && activities.length === 0}
            title="Assistent: consulta l'horari, analitza'l i proposa canvis que només s'apliquen si els confirmes"
          >
            🤖 Assistent
          </button>

          <details
            ref={moreMenuRef}
            className="toolbar-more"
            open={isMoreMenuOpen}
            style={{ marginLeft: 8 }}
            onToggle={(event) => {
              if (event.target.open !== isMoreMenuOpen) {
                setIsMoreMenuOpen(event.target.open);
              }
            }}
          >
            <summary
              title="Model buit, dades actuals i importació d'Excel"
              onClick={(event) => {
                event.preventDefault();
                setIsMoreMenuOpen((prev) => !prev);
              }}
            >
              ⋯ Més
            </summary>
            <div className="toolbar-more-menu">
              <button
                type="button"
                onClick={() => {
                  setIsMoreMenuOpen(false);
                  downloadBlankSpreadsheet();
                }}
                disabled={isLoading || isSaving || isGenerating}
                title="Descarrega un full de càlcul model, buit, per introduir les dades des de zero"
              >
                📥 Model buit (Excel)
              </button>

              <button
                type="button"
                onClick={() => {
                  setIsMoreMenuOpen(false);
                  downloadCurrentSpreadsheet();
                }}
                disabled={isLoading || isSaving || isGenerating}
                title="Descarrega un full de càlcul amb totes les dades acadèmiques actuals"
              >
                📥 Dades actuals (Excel)
              </button>

              <button
                type="button"
                onClick={() => {
                  setIsMoreMenuOpen(false);
                  academicSpreadsheetInputRef.current?.click();
                }}
                disabled={isLoading || isSaving || isGenerating || isImportingSpreadsheet}
                title="Puja un full de càlcul (model omplert) per substituir professors, grups, assignatures i aules"
              >
                {isImportingSpreadsheet ? "Important..." : "📤 Importa Excel"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setIsMoreMenuOpen(false);
                  loadData();
                }}
                disabled={isLoading || isSaving || isGenerating}
                title="Torna a carregar l'horari i les dades des del servidor"
              >
                {isLoading ? "Carregant" : "🔄 Actualitza"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setIsMoreMenuOpen(false);
                  assignCenterAndCoordinationHours();
                }}
                disabled={isLoading || isSaving || isGenerating}
                title="Assigna i mostra les hores de centre i coordinació als professors"
              >
                🏫 Hores de centre
              </button>
              <button
                type="button"
                onClick={() => {
                  setIsMoreMenuOpen(false);
                  clearActiveSchedule();
                }}
                disabled={isLoading || isSaving || isGenerating}
                title="Només buida l'horari actiu i les propostes; conserva totes les dades acadèmiques i el document Excel"
              >
                🗑️ Buida només l'horari
              </button>
              <button
                type="button"
                onClick={() => {
                  setIsMoreMenuOpen(false);
                  clearAllData();
                }}
                disabled={
                  isLoading || isSaving || isGenerating || isImportingSpreadsheet || isImportingWorkbook
                  || isSavingSpreadsheet || Object.values(isSavingEntitySheet).some(Boolean)
                  || isSavingTeacherRestrictions || isSavingGroupRestrictions
                  || Boolean(savingWeeklyFlag) || isSavingActivityRestriction || isClearingAll
                }
                title="Esborra les dades acadèmiques, les propostes, els requisits i l'horari actiu"
              >
                {isClearingAll ? "Esborrant-ho tot..." : "🗑️ Esborra-ho tot"}
              </button>
            </div>
          </details>


        </div>
      </header>

      {(error || successMessage || isSaving || selectedActivityId !== null) && (
        <div className="notification-stack">
          {error && (
            <div
              className="notice notice--toast notice--error"
              onClick={() => setError("")}
              style={{ cursor: "pointer" }}
              title="Clica per tancar"
            >
              {error}
            </div>
          )}
          {successMessage && <div className="notice notice--toast notice--success">{successMessage}</div>}
          {isSaving && <div className="notice notice--toast">Desant moviment</div>}
          {selectedActivityId !== null && (
            <div className="notice notice--toast">Activitat seleccionada: {selectedActivityId}</div>
          )}
        </div>
      )}

      {currentScreen === "academic" && (
        <section className="academic-layout">
          <div className="academic-top">
            <button onClick={() => setAcademicTab("teachers")} className={academicTab === "teachers" ? "active" : ""}>Professors</button>
            <button onClick={() => setAcademicTab("groups")} className={academicTab === "groups" ? "active" : ""}>Grups d'alumnes</button>
            <button onClick={() => setAcademicTab("rooms")} className={academicTab === "rooms" ? "active" : ""}>Aules</button>
            <button onClick={() => { setAcademicTab("coordination"); openEntitySheet("coordination"); }} className={academicTab === "coordination" ? "active" : ""}>Coordinacions ({coordinationMeetings.length})</button>
            <button onClick={() => setAcademicTab("subjects")} className={academicTab === "subjects" ? "active" : ""}>Matèries úniques ({availableSubjectOptions.length})</button>
            <button onClick={() => setAcademicTab("assignments")} className={academicTab === "assignments" ? "active" : ""}>Assignacions docents ({teachingAssignments.length})</button>
            <button style={{ marginLeft: 16 }} onClick={() => refreshAcademicLists()}>Actualitza</button>
          </div>

          <div className="academic-content">
            {academicTab === "teachers" && (
              <div className="teachers-layout">
                <div className="teachers-list">
                <h2>Professors</h2>
                <div style={{ marginBottom: 12 }}>
                  {!entitySheetOpen.teachers ? (
                    <button type="button" onClick={() => openEntitySheet("teachers")}>
                      📊 Vista taula (edició ràpida tipus Excel)
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setEntitySheetOpen((prev) => ({ ...prev, teachers: false }))}
                      disabled={isSavingEntitySheet.teachers}
                    >
                      ← Torna a la vista clàssica
                    </button>
                  )}
                </div>
                {entitySheetOpen.teachers ? (
                  <div>
                    <div className="muted" style={{ marginBottom: 8 }}>
                      Doble clic per editar. Copia/enganxa des d'Excel o Google Sheets. La resta de
                      restriccions horàries es continuen editant des del panell de la dreta; «Tutor/a de» és
                      informatiu i s'edita a la pestanya Grups.
                    </div>
                    <DataSheetGrid
                      value={entitySheetRows.teachers}
                      onChange={(rows) => setEntitySheetRows((prev) => ({ ...prev, teachers: rows }))}
                      columns={TEACHER_SHEET_COLUMNS}
                      height={480}
                      rowHeight={32}
                    />
                    <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                      <button type="button" onClick={() => saveEntitySheet("teachers")} disabled={isSavingEntitySheet.teachers}>
                        {isSavingEntitySheet.teachers ? "Desant..." : "Desa els canvis"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setEntitySheetOpen((prev) => ({ ...prev, teachers: false }))}
                        disabled={isSavingEntitySheet.teachers}
                      >
                        Cancel·la
                      </button>
                    </div>
                  </div>
                ) : (
                <>
                {(() => {
                  const management = teachers.filter(isManagementTeam);
                  const sharedCoordinations = Object.values(
                    teachers
                      .filter((t) => String(t.coordination_name || "").trim() && Number(t.coordination_hours) > 0)
                      .reduce((acc, t) => {
                        const key = String(t.coordination_name).trim().toLowerCase();
                        (acc[key] = acc[key] || { name: String(t.coordination_name).trim(), members: [] }).members.push(t.name);
                        return acc;
                      }, {})
                  ).filter((entry) => entry.members.length >= 2);
                  if (management.length === 0 && sharedCoordinations.length === 0) return null;
                  return (
                    <div style={{ border: "1px solid #c9d3e0", borderRadius: 8, padding: 10, marginBottom: 12, fontSize: "0.85rem" }}>
                      {management.length > 0 && (
                        <>
                          <strong>Equip directiu (hores de coordinació ED)</strong>
                          <div className="muted" style={{ margin: "4px 0 8px" }}>
                            Tria quants dies de classe (amb alumnes) pot tenir cada membre per setmana. Les hores de
                            coordinació, reunions i hores de centre no compten com a dia de classe.
                          </div>
                          <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
                            {management.map((t) => (
                              <label key={t.name} style={{ display: "flex", gap: 6, alignItems: "center" }}>
                                {t.name}
                                <select
                                  value={t.max_days || ""}
                                  onChange={async (event) => {
                                    const value = event.target.value;
                                    const res = await updateTeacher(t.name, { max_days: value === "" ? 0 : Number(value) });
                                    if (res.ok) {
                                      await refreshAcademicLists();
                                    } else {
                                      alert("No s'ha pogut desar el màxim de dies.");
                                    }
                                  }}
                                >
                                  <option value="">Sense límit</option>
                                  {[1, 2, 3, 4, 5].map((days) => (
                                    <option key={days} value={days}>{days} {days === 1 ? "dia" : "dies"}</option>
                                  ))}
                                </select>
                              </label>
                            ))}
                          </div>
                        </>
                      )}
                      {sharedCoordinations.length > 0 && (
                        <div style={{ marginTop: management.length > 0 ? 10 : 0 }}>
                          <strong>Coordinacions compartides</strong>
                          <div className="muted" style={{ marginTop: 4 }}>
                            {sharedCoordinations.map((entry) => `${entry.name}: ${entry.members.join(", ")}`).join(" · ")}.
                            {" "}Cada una es col·loca com una sola reunió a la mateixa hora per a tots els membres
                            (en repartir les hores de centre i coordinació).
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })()}
                <input
                  type="text"
                  placeholder="Cerca professors..."
                  value={academicSearch}
                  onChange={(event) => setAcademicSearch(event.target.value)}
                  style={{ marginBottom: 10, padding: "6px 10px", width: "260px" }}
                />
                {teachers.some((t) => t.active === false) && (
                  <label style={{ marginLeft: 12, fontSize: 13 }}>
                    <input
                      type="checkbox"
                      checked={showInactiveTeachers}
                      onChange={(event) => setShowInactiveTeachers(event.target.checked)}
                    />{" "}
                    Mostra inactius ({teachers.filter((t) => t.active === false).length})
                  </label>
                )}
                <table className="academic-table">
                  <thead>
                    <tr>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("name", setAcademicSort)}>Nom{sortIndicator("name", academicSort)}</th>
                      <th>Actiu</th>
                      <th>Dedicació</th>
                      <th>DNI</th>
                      <th>Hores de centre</th>
                      <th>Coordinació</th>
                      <th title="Reunió de claustre de dimecres (14–15 h). Desmarqueu-la si el professor no hi assisteix.">Claustre</th>
                      <th title="Coordinació setmanal de dimecres (15–16 h). Desmarqueu-la si el professor no hi assisteix.">Coord. setmanal</th>
                      <th>Màx. dies/setmana</th>
                      <th title="Dies que pot venir al centre per qualsevol motiu (classe, coordinació, reunions...). Límit estricte.">Màx. dies assistència</th>
                      <th title="Pot fer jornada partida (anar a casa entre matí i tarda): no se li omplen els forats amb hores de centre.">Jornada partida</th>
                      <th>Tutor/a de</th>
                      <th>Restriccions</th>
                      <th>Accions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {applyAcademicSort(teachers.filter((t) => (showInactiveTeachers || t.active !== false) && matchesSearch(academicSearch, [t.name])), academicSort).map((t) => {
                      const restriction = teacherRestrictions.find((item) => item.teacher === t.name);
                      const manualCount = (restriction?.unavailable_slots || []).length;
                      return (
                      <tr key={t.name}>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              value={teacherEditValues.name}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, name: event.target.value })}
                            />
                          ) : (
                            t.name
                          )}
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              type="checkbox"
                              checked={teacherEditValues.active}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, active: event.target.checked })}
                            />
                          ) : (
                            t.active !== false ? "Sí" : "No"
                          )}
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              type="number"
                              min="0"
                              max="100"
                              step="0.5"
                              className="hours-input"
                              placeholder="%"
                              value={teacherEditValues.dedication_pct}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, dedication_pct: event.target.value })}
                            />
                          ) : t.contract_hours ? (
                            <span title={`Lectives ${t.contract_hours.lective} h + centre ${t.contract_hours.centre} h + preparació ${t.contract_hours.preparation} h = ${t.contract_hours.total} h`}>
                              {t.contract_hours.pct}% · {t.contract_hours.total}h
                            </span>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              type="text"
                              style={{ width: 100 }}
                              value={teacherEditValues.dni}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, dni: event.target.value })}
                            />
                          ) : (
                            t.dni || <span className="muted">—</span>
                          )}
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              type="number"
                              min="0"
                              step="0.5"
                              className="hours-input"
                              placeholder="0"
                              value={teacherEditValues.center_hours}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, center_hours: event.target.value })}
                            />
                          ) : (
                            t.center_hours || t.center_hours === 0 ? `${t.center_hours}h` : <span className="muted">—</span>
                          )}
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <div className="coordination-cell">
                              <input
                                type="text"
                                placeholder="Nom de la coordinació"
                                value={teacherEditValues.coordination_name}
                                onChange={(event) => setTeacherEditValues({ ...teacherEditValues, coordination_name: event.target.value })}
                              />
                              <input
                                type="number"
                                min="0"
                                step="0.5"
                                className="hours-input"
                                placeholder="Hores"
                                value={teacherEditValues.coordination_hours}
                                onChange={(event) => setTeacherEditValues({ ...teacherEditValues, coordination_hours: event.target.value })}
                              />
                            </div>
                          ) : t.coordination_name ? (
                            <span>{t.coordination_name} <span className="muted">({t.coordination_hours || 0}h)</span></span>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td style={{ textAlign: "center" }}>
                          <input
                            type="checkbox"
                            aria-label={`Claustre de ${t.name}`}
                            checked={restriction ? restriction.weekly_meeting_active !== false : true}
                            disabled={savingWeeklyFlag === t.name}
                            onChange={(event) => setTeacherWeeklyFlag(t.name, "weekly_meeting_active", event.target.checked)}
                          />
                        </td>
                        <td style={{ textAlign: "center" }}>
                          <input
                            type="checkbox"
                            aria-label={`Coordinació setmanal de ${t.name}`}
                            checked={restriction ? restriction.weekly_coordination_active !== false : true}
                            disabled={savingWeeklyFlag === t.name}
                            onChange={(event) => setTeacherWeeklyFlag(t.name, "weekly_coordination_active", event.target.checked)}
                          />
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              type="number"
                              min="1"
                              max="5"
                              step="1"
                              className="hours-input"
                              placeholder="Sense límit"
                              value={teacherEditValues.max_days}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, max_days: event.target.value })}
                            />
                          ) : t.max_days ? (
                            `${t.max_days} dies`
                          ) : (
                            <span className="muted">Sense límit</span>
                          )}
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              type="number"
                              min="1"
                              max="5"
                              step="1"
                              className="hours-input"
                              placeholder="Sense límit"
                              value={teacherEditValues.max_attendance_days ?? ""}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, max_attendance_days: event.target.value })}
                            />
                          ) : t.max_attendance_days ? (
                            `${t.max_attendance_days} dies`
                          ) : (
                            <span className="muted">Sense límit</span>
                          )}
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <input
                              type="checkbox"
                              checked={teacherEditValues.split_shift === true}
                              onChange={(event) => setTeacherEditValues({ ...teacherEditValues, split_shift: event.target.checked })}
                            />
                          ) : t.split_shift ? (
                            "Sí"
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td>
                          {t.tutor_of ? t.tutor_of : <span className="muted">—</span>}
                        </td>
                        <td>
                          {manualCount > 0 && (
                            <span>{manualCount} franges no disponibles</span>
                          )}
                          {" "}
                          <button
                            type="button"
                            className={teacherRestrictionEditor === t.name ? "active" : ""}
                            onClick={() => {
                              const opening = teacherRestrictionEditor !== t.name;
                              openTeacherRestrictionEditor(opening ? t.name : "");
                              if (opening) {
                                setTimeout(() => document.getElementById("teacher-restrictions-panel")?.scrollIntoView({ behavior: "smooth", block: "start" }), 250);
                              }
                            }}
                          >
                            {teacherRestrictionEditor === t.name ? "Editant…" : "Hores / restriccions"}
                          </button>
                        </td>
                        <td>
                          {teacherEdit === t.name ? (
                            <>
                              <button onClick={async () => {
                                const payload = {
                                  name: teacherEditValues.name,
                                  active: teacherEditValues.active,
                                  dedication_pct: teacherEditValues.dedication_pct === "" ? 0 : Number(teacherEditValues.dedication_pct),
                                  dni: teacherEditValues.dni,
                                  center_hours: teacherEditValues.center_hours === "" ? null : Number(teacherEditValues.center_hours),
                                  coordination_name: teacherEditValues.coordination_name,
                                  coordination_hours: teacherEditValues.coordination_hours === "" ? null : Number(teacherEditValues.coordination_hours),
                                  max_days: teacherEditValues.max_days === "" ? 0 : Number(teacherEditValues.max_days),
                                  max_attendance_days: teacherEditValues.max_attendance_days === "" || teacherEditValues.max_attendance_days == null ? 0 : Number(teacherEditValues.max_attendance_days),
                                  split_shift: teacherEditValues.split_shift === true,
                                };
                                const res = await updateTeacher(t.name, payload);
                                if (res.ok) {
                                  setTeacherEdit(null);
                                  await refreshAcademicLists();
                                } else {
                                  alert("No s'ha pogut actualitzar el professor.");
                                }
                              }}>Desa</button>
                              <button onClick={() => setTeacherEdit(null)}>Cancel·la</button>
                            </>
                          ) : (
                            <>
                              <button onClick={() => {
                                setTeacherEdit(t.name);
                                setTeacherEditValues({
                                  name: t.name,
                                  active: t.active !== false,
                                  dedication_pct: t.dedication_pct ?? "",
                                  dni: t.dni || "",
                                  center_hours: t.center_hours ?? "",
                                  coordination_name: t.coordination_name || "",
                                  coordination_hours: t.coordination_hours ?? "",
                                  max_days: t.max_days ?? "",
                                  max_attendance_days: t.max_attendance_days ?? "",
                                  split_shift: t.split_shift === true,
                                });
                              }}>Edita</button>
                              <button onClick={async () => {
                                const res = await deleteTeacher(t.name);
                                if (res.ok) await refreshAcademicLists(); else alert("No s'ha pogut eliminar el professor.");
                              }}>Elimina</button>
                            </>
                          )}
                        </td>
                      </tr>
                      );
                    })}
                    <tr>
                      <td>
                        <input
                          value={teacherDraft.name}
                          placeholder="Nom"
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, name: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="checkbox"
                          checked={teacherDraft.active}
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, active: event.target.checked })}
                        />
                      </td>
                      <td>
                        <input
                          type="number"
                          min="0"
                          max="100"
                          step="0.5"
                          className="hours-input"
                          placeholder="%"
                          value={teacherDraft.dedication_pct}
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, dedication_pct: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="text"
                          style={{ width: 100 }}
                          value={teacherDraft.dni}
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, dni: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="number"
                          min="0"
                          step="0.5"
                          className="hours-input"
                          placeholder="0"
                          value={teacherDraft.center_hours}
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, center_hours: event.target.value })}
                        />
                      </td>
                      <td>
                        <div className="coordination-cell">
                          <input
                            type="text"
                            placeholder="Nom de la coordinació"
                            value={teacherDraft.coordination_name}
                            onChange={(event) => setTeacherDraft({ ...teacherDraft, coordination_name: event.target.value })}
                          />
                          <input
                            type="number"
                            min="0"
                            step="0.5"
                            className="hours-input"
                            placeholder="Hores"
                            value={teacherDraft.coordination_hours}
                            onChange={(event) => setTeacherDraft({ ...teacherDraft, coordination_hours: event.target.value })}
                          />
                        </div>
                      </td>
                      <td></td>
                      <td></td>
                      <td>
                        <input
                          type="number"
                          min="1"
                          max="5"
                          step="1"
                          className="hours-input"
                          placeholder="Sense límit"
                          value={teacherDraft.max_days}
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, max_days: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="number"
                          min="1"
                          max="5"
                          step="1"
                          className="hours-input"
                          placeholder="Sense límit"
                          value={teacherDraft.max_attendance_days ?? ""}
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, max_attendance_days: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="checkbox"
                          checked={teacherDraft.split_shift === true}
                          onChange={(event) => setTeacherDraft({ ...teacherDraft, split_shift: event.target.checked })}
                        />
                      </td>
                      <td>
                        <button onClick={async () => {
                          if (!teacherDraft.name) {
                            alert("El nom del professor és obligatori");
                            return;
                          }
                          const payload = {
                            ...teacherDraft,
                            dedication_pct: teacherDraft.dedication_pct === "" ? 0 : Number(teacherDraft.dedication_pct),
                            center_hours: teacherDraft.center_hours === "" ? null : Number(teacherDraft.center_hours),
                            coordination_hours: teacherDraft.coordination_hours === "" ? null : Number(teacherDraft.coordination_hours),
                            max_days: teacherDraft.max_days === "" ? 0 : Number(teacherDraft.max_days),
                            max_attendance_days: teacherDraft.max_attendance_days === "" || teacherDraft.max_attendance_days == null ? 0 : Number(teacherDraft.max_attendance_days),
                          };
                          const res = await createTeacher(payload);
                          if (res.ok) {
                            setTeacherDraft({ name: "", active: true, dedication_pct: "", dni: "", center_hours: "", coordination_name: "", coordination_hours: "", max_days: "", max_attendance_days: "", split_shift: false });
                            await refreshAcademicLists();
                          } else {
                            alert("No s'ha pogut crear el professor.");
                          }
                        }}>Afegeix</button>
                      </td>
                    </tr>
                  </tbody>
                </table>
                </>
                )}
                </div>
                <div className="teachers-restrictions-panel" id="teacher-restrictions-panel">
                  <h2>Hores disponibles i restriccions</h2>
                  {renderTeacherRestrictionEditor()}
                </div>
              </div>
            )}

            {academicTab === "groups" && (
              <div>
                <h2>Grups d'alumnes</h2>
                <div style={{ marginBottom: 12 }}>
                  {!entitySheetOpen.groups ? (
                    <button type="button" onClick={() => openEntitySheet("groups")}>
                      📊 Vista taula (edició ràpida tipus Excel)
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setEntitySheetOpen((prev) => ({ ...prev, groups: false }))}
                      disabled={isSavingEntitySheet.groups}
                    >
                      ← Torna a la vista clàssica
                    </button>
                  )}
                </div>
                {entitySheetOpen.groups ? (
                  <div>
                    <div className="muted" style={{ marginBottom: 8 }}>
                      Doble clic per editar. Copia/enganxa des d'Excel o Google Sheets. Les restriccions
                      horàries es continuen editant des del panell corresponent.
                    </div>
                    <DataSheetGrid
                      value={entitySheetRows.groups}
                      onChange={(rows) => setEntitySheetRows((prev) => ({ ...prev, groups: rows }))}
                      columns={GROUP_SHEET_COLUMNS}
                      height={480}
                      rowHeight={32}
                    />
                    <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                      <button type="button" onClick={() => saveEntitySheet("groups")} disabled={isSavingEntitySheet.groups}>
                        {isSavingEntitySheet.groups ? "Desant..." : "Desa els canvis"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setEntitySheetOpen((prev) => ({ ...prev, groups: false }))}
                        disabled={isSavingEntitySheet.groups}
                      >
                        Cancel·la
                      </button>
                    </div>
                  </div>
                ) : (
                <>
                <input
                  type="text"
                  placeholder="Cerca grups..."
                  value={academicSearch}
                  onChange={(event) => setAcademicSearch(event.target.value)}
                  style={{ marginBottom: 10, padding: "6px 10px", width: "260px" }}
                />
                <table className="academic-table">
                  <thead>
                    <tr>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("name", setAcademicSort)}>Nom{sortIndicator("name", academicSort)}</th>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("tutor", setAcademicSort)}>Tutor{sortIndicator("tutor", academicSort)}</th>
                      <th>Actiu</th>
                      <th title="Permet dues assignatures del mateix grup a la mateixa hora, amb professor i aula diferents">Desdoblat</th>
                      <th>Accions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {applyAcademicSort(groups.filter((g) => matchesSearch(academicSearch, [g.name, g.tutor])), academicSort).map((g) => (
                      <tr key={g.name}>
                        <td>
                          {groupEdit === g.name ? (
                            <input
                              value={groupEditValues.name}
                              onChange={(event) => setGroupEditValues({ ...groupEditValues, name: event.target.value })}
                            />
                          ) : (
                            g.name
                          )}
                        </td>
                        <td>
                          {groupEdit === g.name ? (
                            <select
                              value={groupEditValues.tutor}
                              onChange={(event) => setGroupEditValues({ ...groupEditValues, tutor: event.target.value })}
                            >
                              <option value="">— Sense tutor —</option>
                              {teachers.map((t) => (
                                <option key={t.name} value={t.name}>{t.name}</option>
                              ))}
                            </select>
                          ) : (
                            g.tutor || "-"
                          )}
                        </td>
                        <td>
                          {groupEdit === g.name ? (
                            <input
                              type="checkbox"
                              checked={groupEditValues.active}
                              onChange={(event) => setGroupEditValues({ ...groupEditValues, active: event.target.checked })}
                            />
                          ) : (
                            g.active !== false ? "Sí" : "No"
                          )}
                        </td>
                        <td>
                          {groupEdit === g.name ? (
                            <input
                              type="checkbox"
                              checked={Boolean(groupEditValues.is_split)}
                              onChange={(event) => setGroupEditValues({ ...groupEditValues, is_split: event.target.checked })}
                            />
                          ) : (
                            g.is_split ? "Sí" : "No"
                          )}
                        </td>
                        <td>
                          {groupEdit === g.name ? (
                            <>
                              <button onClick={async () => {
                                const payload = {
                                  name: groupEditValues.name,
                                  tutor: groupEditValues.tutor,
                                  active: groupEditValues.active,
                                  is_split: groupEditValues.is_split,
                                };
                                const res = await updateGroup(g.name, payload);
                                if (res.ok) {
                                  setGroupEdit(null);
                                  await refreshAcademicLists();
                                } else {
                                  alert("No s'ha pogut actualitzar el grup.");
                                }
                              }}>Desa</button>
                              <button onClick={() => setGroupEdit(null)}>Cancel·la</button>
                            </>
                          ) : (
                            <>
                              <button
                                onClick={() => {
                                  setSelectedGroup(g.name);
                                  setTimeout(() => document.getElementById("group-restrictions-panel")?.scrollIntoView({ behavior: "smooth", block: "start" }), 250);
                                }}
                                title="Hores no disponibles, màxims i excepcions d'aquest grup"
                              >
                                Hores / restriccions
                              </button>
                              <button onClick={() => {
                                setGroupEdit(g.name);
                                setGroupEditValues({ name: g.name, tutor: g.tutor || "", active: g.active !== false, is_split: Boolean(g.is_split) });
                              }}>Edita</button>
                              <button onClick={async () => {
                                const res = await deleteGroup(g.name);
                                if (res.ok) await refreshAcademicLists(); else alert("No s'ha pogut eliminar el grup.");
                              }}>Elimina</button>
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <input
                          value={groupDraft.name}
                          placeholder="Nom"
                          onChange={(event) => setGroupDraft({ ...groupDraft, name: event.target.value })}
                        />
                      </td>
                      <td>
                        <select
                          value={groupDraft.tutor}
                          onChange={(event) => setGroupDraft({ ...groupDraft, tutor: event.target.value })}
                        >
                          <option value="">— Sense tutor —</option>
                          {teachers.map((t) => (
                            <option key={t.name} value={t.name}>{t.name}</option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <input
                          type="checkbox"
                          checked={groupDraft.active}
                          onChange={(event) => setGroupDraft({ ...groupDraft, active: event.target.checked })}
                        />
                      </td>
                      <td>
                        <button onClick={async () => {
                          if (!groupDraft.name) {
                            alert("El nom del grup és obligatori");
                            return;
                          }
                          const res = await createGroup(groupDraft);
                          if (res.ok) {
                            setGroupDraft({ name: "", tutor: "", active: true });
                            await refreshAcademicLists();
                          } else {
                            alert("No s'ha pogut crear el grup.");
                          }
                        }}>Afegeix</button>
                      </td>
                    </tr>
                  </tbody>
                </table>
                {renderGroupRestrictionsPanel()}
                </>
                )}
              </div>
            )}

            {academicTab === "coordination" && (
              <div>
                <h2>Reunions de coordinació conjuntes</h2>
                <div className="muted" style={{ marginBottom: 8 }}>
                  Cada reunió es reserva abans de generar les classes, amb el coordinador/a i els participants. Es posen sempre el dia i dins la franja indicats al full (si el dia és buit, pot ser qualsevol dia; si la franja és buida, tota la jornada); si no hi caben, surten a les incidències. Les del mateix nom de sèrie es posen seguides. Doble clic per editar; per afegir-ne una, escriu a la darrera fila.
                </div>
                {entitySheetOpen.coordination ? (
                  <div>
                    <DataSheetGrid
                      value={entitySheetRows.coordination}
                      onChange={(rows) => setEntitySheetRows((prev) => ({ ...prev, coordination: rows }))}
                      columns={COORDINATION_SHEET_COLUMNS}
                      height={320}
                      rowHeight={32}
                    />
                    <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                      <button type="button" onClick={() => saveEntitySheet("coordination")} disabled={isSavingEntitySheet.coordination}>
                        {isSavingEntitySheet.coordination ? "Desant..." : "Desa els canvis"}
                      </button>
                      <button
                        type="button"
                        onClick={() => openEntitySheet("coordination")}
                        disabled={isSavingEntitySheet.coordination}
                      >
                        Descarta els canvis
                      </button>
                    </div>
                  </div>
                ) : (
                  <button type="button" onClick={() => openEntitySheet("coordination")}>Edita les reunions</button>
                )}
              </div>
            )}

            {academicTab === "rooms" && (
              <div>
                <h2>Aules</h2>
                <div style={{ marginBottom: 12 }}>
                  {!entitySheetOpen.rooms ? (
                    <button type="button" onClick={() => openEntitySheet("rooms")}>
                      📊 Vista taula (edició ràpida tipus Excel)
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setEntitySheetOpen((prev) => ({ ...prev, rooms: false }))}
                      disabled={isSavingEntitySheet.rooms}
                    >
                      ← Torna a la vista clàssica
                    </button>
                  )}
                </div>
                {entitySheetOpen.rooms ? (
                  <div>
                    <div className="muted" style={{ marginBottom: 8 }}>
                      Doble clic per editar. Copia/enganxa des d'Excel o Google Sheets.
                    </div>
                    <DataSheetGrid
                      value={entitySheetRows.rooms}
                      onChange={(rows) => setEntitySheetRows((prev) => ({ ...prev, rooms: rows }))}
                      columns={ROOM_SHEET_COLUMNS}
                      height={480}
                      rowHeight={32}
                    />
                    <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                      <button type="button" onClick={() => saveEntitySheet("rooms")} disabled={isSavingEntitySheet.rooms}>
                        {isSavingEntitySheet.rooms ? "Desant..." : "Desa els canvis"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setEntitySheetOpen((prev) => ({ ...prev, rooms: false }))}
                        disabled={isSavingEntitySheet.rooms}
                      >
                        Cancel·la
                      </button>
                    </div>
                  </div>
                ) : (
                <>
                <input
                  type="text"
                  placeholder="Cerca aules..."
                  value={academicSearch}
                  onChange={(event) => setAcademicSearch(event.target.value)}
                  style={{ marginBottom: 10, padding: "6px 10px", width: "260px" }}
                />
                <table className="academic-table">
                  <thead>
                    <tr>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("name", setAcademicSort)}>Nom{sortIndicator("name", academicSort)}</th>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("capacity", setAcademicSort)}>Capacitat{sortIndicator("capacity", academicSort)}</th>
                      <th>Accions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {applyAcademicSort(rooms.filter((r) => matchesSearch(academicSearch, [r.name])), academicSort).map((r) => (
                      <React.Fragment key={r.name}>
                      <tr>
                        <td>
                          {roomEdit === r.name ? (
                            <input
                              value={roomEditValues.name}
                              onChange={(event) => setRoomEditValues({ ...roomEditValues, name: event.target.value })}
                            />
                          ) : (
                            r.name
                          )}
                        </td>
                        <td>
                          {roomEdit === r.name ? (
                            <input
                              type="number"
                              min="0"
                              value={roomEditValues.capacity}
                              onChange={(event) => setRoomEditValues({ ...roomEditValues, capacity: event.target.value })}
                            />
                          ) : (
                            r.capacity ?? "-"
                          )}
                        </td>
                        <td>
                          {roomEdit === r.name ? (
                            <>
                              <button onClick={async () => {
                                const payload = {
                                  name: roomEditValues.name,
                                  capacity: parseInt(roomEditValues.capacity, 10) || 0,
                                  unavailable_slots: roomEditValues.unavailable_slots || [],
                                };
                                const res = await updateRoom(r.name, payload);
                                if (res.ok) {
                                  setRoomEdit(null);
                                  await refreshAcademicLists();
                                } else {
                                  alert("No s'ha pogut actualitzar l'aula.");
                                }
                              }}>Desa</button>
                              <button onClick={() => setRoomEdit(null)}>Cancel·la</button>
                            </>
                          ) : (
                            <>
                              <button onClick={() => {
                                setRoomEdit(r.name);
                                setRoomEditValues({ name: r.name, capacity: r.capacity ?? "", unavailable_slots: r.unavailable_slots || [] });
                              }}>Edita</button>
                              <button onClick={async () => {
                                const res = await deleteRoom(r.name);
                                if (res.ok) await refreshAcademicLists(); else alert("No s'ha pogut eliminar l'aula.");
                              }}>Elimina</button>
                            </>
                          )}
                        </td>
                      </tr>
                      {roomEdit === r.name ? (
                        <tr>
                          <td colSpan={3}>
                            <div className="restriction-presets">
                              <button type="button" onClick={() => applyUnavailablePreset("entre-10-14", roomEditValues, setRoomEditValues, "unavailable_slots", setRoomUnavailableSelectionAnchor)}>Entre les 10:00 i les 14:00 (tots els dies)</button>
                              <button
                                type="button"
                                className="ghost"
                                onClick={() => clearAvailabilitySelection(roomEditValues, setRoomEditValues, "unavailable_slots", setRoomUnavailableSelectionAnchor)}
                              >
                                Neteja selecció
                              </button>
                            </div>
                            <div className="availability-grid-wrap">
                              <table className="availability-grid">
                                <thead>
                                  <tr>
                                    <th></th>
                                    {HOURS.map((hour) => (
                                      <th key={hour}>{hour}</th>
                                    ))}
                                  </tr>
                                </thead>
                                <tbody>
                                  {DAYS.map((day) => (
                                    <tr key={day}>
                                      <td className="availability-grid-daylabel">{dayAbbr(day)}</td>
                                      {HOURS.map((hour) => {
                                        const slotKey = `${day}-${hour}`;
                                        const isUnavailable = (roomEditValues.unavailable_slots || []).includes(slotKey);
                                        const cellClass = isUnavailable
                                          ? "availability-cell availability-cell--unavailable"
                                          : "availability-cell";
                                        return (
                                          <td key={slotKey}>
                                            <button
                                              type="button"
                                              className={cellClass}
                                              onMouseDown={(event) => { event.preventDefault(); if (!event.shiftKey) setRoomUnavailableSelectionAnchor(slotKey); }}
                                              onClick={(event) => updateAvailabilitySelection(slotKey, event, roomEditValues, setRoomEditValues, "unavailable_slots", roomUnavailableSelectionAnchor, setRoomUnavailableSelectionAnchor)}
                                            />
                                          </td>
                                        );
                                      })}
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          </td>
                        </tr>
                      ) : null}
                    </React.Fragment>
                    ))}
                    <tr>
                      <td>
                        <input
                          value={roomDraft.name}
                          placeholder="Nom"
                          onChange={(event) => setRoomDraft({ ...roomDraft, name: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="number"
                          min="0"
                          value={roomDraft.capacity}
                          placeholder="Capacitat"
                          onChange={(event) => setRoomDraft({ ...roomDraft, capacity: event.target.value })}
                        />
                      </td>
                      <td>
                        <button onClick={async () => {
                          if (!roomDraft.name) {
                            alert("El nom de l'aula és obligatori");
                            return;
                          }
                          const payload = {
                            name: roomDraft.name,
                            capacity: parseInt(roomDraft.capacity, 10) || 0,
                          };
                          const res = await createRoom(payload);
                          if (res.ok) {
                            setRoomDraft({ name: "", capacity: "" });
                            await refreshAcademicLists();
                          } else {
                            alert("No s'ha pogut crear l'aula.");
                          }
                        }}>Afegeix</button>
                      </td>
                    </tr>
                  </tbody>
                </table>
                </>
                )}
              </div>
            )}

            {academicTab === "subjects" && (
              <div>
                <h2>Assignatures</h2>
                <table className="academic-table">
                  <thead>
                    <tr>
                      <th>Nom</th>
                      <th>Grup</th>
                      <th>Hores setmanals</th>
                      <th>Durades de sessió permeses</th>
                      <th>Accions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {availableSubjectOptions.map((subject) => (
                      <tr key={subject.name}>
                        <td>
                          {subjectEdit === subject.name ? (
                            <input
                              value={subjectEditValues.name}
                              onChange={(event) => setSubjectEditValues({ ...subjectEditValues, name: event.target.value })}
                            />
                          ) : subject.name}
                        </td>
                        <td>
                          {subjectEdit === subject.name ? (
                            <select
                              value={subjectEditValues.group}
                              onChange={(event) => setSubjectEditValues({ ...subjectEditValues, group: event.target.value })}
                            >
                              <option value="">— Sense grup —</option>
                              {groups.map((g) => (
                                <option key={g.name} value={g.name}>{g.name}</option>
                              ))}
                            </select>
                          ) : subject.group || "—"}
                        </td>
                        <td>
                          {subjectEdit === subject.name ? (
                            <input
                              type="number"
                              min="0"
                              step="0.5"
                              value={subjectEditValues.weekly_hours}
                              onChange={(event) => setSubjectEditValues({ ...subjectEditValues, weekly_hours: event.target.value })}
                            />
                          ) : subject.weekly_hours || "—"}
                        </td>
                        <td>
                          {subjectEdit === subject.name ? (
                            <input
                              value={subjectEditValues.allowed_session_lengths}
                              placeholder="2+3"
                              onChange={(event) => setSubjectEditValues({ ...subjectEditValues, allowed_session_lengths: event.target.value })}
                            />
                          ) : formatSessionLengths(subject.allowed_session_lengths)}
                        </td>
                        <td>
                          {subjectEdit === subject.name ? (
                            <>
                              <button type="button" onClick={async () => {
                                const newName = subjectEditValues.name.trim();
                                if (!newName) {
                                  alert("El nom de l'assignatura és obligatori");
                                  return;
                                }
                                const result = await updateSubject(subject.name, {
                                  name: newName,
                                  group: subjectEditValues.group,
                                  weekly_hours: subjectEditValues.weekly_hours === "" ? 0 : Number(subjectEditValues.weekly_hours),
                                  allowed_session_lengths: parseSessionLengths(subjectEditValues.allowed_session_lengths),
                                });
                                if (!result.ok) {
                                  alert(result.data?.detail || "No s'ha pogut actualitzar l'assignatura.");
                                  return;
                                }
                                setSubjectEdit(null);
                                await refreshAcademicLists();
                              }}>Desa</button>
                              <button type="button" onClick={() => setSubjectEdit(null)}>Cancel·la</button>
                            </>
                          ) : (
                            <>
                              <button type="button" onClick={() => {
                                setSubjectEdit(subject.name);
                                setSubjectEditValues({
                                  name: subject.name,
                                  group: subject.group || "",
                                  weekly_hours: subject.weekly_hours ?? "",
                                  allowed_session_lengths: formatSessionLengths(subject.allowed_session_lengths),
                                });
                              }}>Edita</button>
                              <button type="button" onClick={async () => {
                                const result = await deleteSubject(subject.name);
                                if (!result.ok) {
                                  alert(result.data?.detail || "No s'ha pogut eliminar l'assignatura.");
                                  return;
                                }
                                await refreshAcademicLists();
                              }}>Elimina</button>
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                    <tr>
                      <td>
                        <input
                          value={subjectDraft.name}
                          placeholder="Nom"
                          onChange={(event) => setSubjectDraft({ ...subjectDraft, name: event.target.value })}
                        />
                      </td>
                      <td>
                        <select
                          value={subjectDraft.group}
                          onChange={(event) => setSubjectDraft({ ...subjectDraft, group: event.target.value })}
                        >
                          <option value="">— Sense grup —</option>
                          {groups.map((g) => (
                            <option key={g.name} value={g.name}>{g.name}</option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <input
                          type="number"
                          min="0"
                          step="0.5"
                          value={subjectDraft.weekly_hours}
                          placeholder="0"
                          onChange={(event) => setSubjectDraft({ ...subjectDraft, weekly_hours: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          value={subjectDraft.allowed_session_lengths}
                          placeholder="2+3"
                          onChange={(event) => setSubjectDraft({ ...subjectDraft, allowed_session_lengths: event.target.value })}
                        />
                      </td>
                      <td>
                        <button type="button" onClick={async () => {
                          const name = subjectDraft.name.trim();
                          if (!name) {
                            alert("El nom de l'assignatura és obligatori");
                            return;
                          }
                          const result = await createSubject({
                            name,
                            group: subjectDraft.group,
                            weekly_hours: subjectDraft.weekly_hours === "" ? 0 : Number(subjectDraft.weekly_hours),
                            allowed_session_lengths: parseSessionLengths(subjectDraft.allowed_session_lengths),
                          });
                          if (!result.ok) {
                            alert(result.data?.detail || "No s'ha pogut crear l'assignatura.");
                            return;
                          }
                          setSubjectDraft({ name: "", group: "", weekly_hours: "", allowed_session_lengths: "" });
                          await refreshAcademicLists();
                        }}>Afegeix</button>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}

            {academicTab === "assignments" && (
              <div>
                <h2>Assignacions docents</h2>
                {availableSubjectOptions.length === 0 && (
                  <div className="notice" style={{ marginBottom: 12 }}>
                    Encara no hi ha cap assignatura creada. Crea-la abans d'afegir una assignació.
                    <button type="button" style={{ marginLeft: 10 }} onClick={() => setAcademicTab("subjects")}>
                      Crea una assignatura
                    </button>
                  </div>
                )}

                <div style={{ marginBottom: 12 }}>
                  {!useSpreadsheetView ? (
                    <button type="button" onClick={openSpreadsheetView}>
                      📊 Vista taula (edició ràpida tipus Excel)
                    </button>
                  ) : (
                    <button type="button" onClick={() => setUseSpreadsheetView(false)} disabled={isSavingSpreadsheet}>
                      ← Torna a la vista clàssica
                    </button>
                  )}
                </div>

                {useSpreadsheetView ? (
                  <div>
                    <div className="muted" style={{ marginBottom: 8 }}>
                      Doble clic per editar una cel·la. Navega amb el teclat. Selecciona un rang i copia/enganxa
                      amb Ctrl/Cmd+C i Ctrl/Cmd+V, també des d'Excel o Google Sheets. Afegeix files noves des del
                      final de la taula; esborra-les seleccionant-les i prement Suprimir.
                    </div>
                    <DataSheetGrid
                      value={spreadsheetRows}
                      onChange={setSpreadsheetRows}
                      columns={ASSIGNMENT_SHEET_COLUMNS}
                      height={480}
                      rowHeight={32}
                    />
                    <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                      <button type="button" onClick={saveSpreadsheetRows} disabled={isSavingSpreadsheet}>
                        {isSavingSpreadsheet ? "Desant..." : "Desa els canvis"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setUseSpreadsheetView(false)}
                        disabled={isSavingSpreadsheet}
                      >
                        Cancel·la
                      </button>
                    </div>
                  </div>
                ) : (
                <>
                <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}>
                  <input
                    type="text"
                    placeholder="Cerca assignacions..."
                    value={academicSearch}
                    onChange={(event) => setAcademicSearch(event.target.value)}
                    style={{ padding: "6px 10px", width: "260px" }}
                  />
                  <select
                    value={academicAssignmentGroupFilter}
                    onChange={(event) => setAcademicAssignmentGroupFilter(event.target.value)}
                    style={{ padding: "6px 10px" }}
                  >
                    <option value="">Tots els grups</option>
                    {timetableGroupOptions.map((group) => (
                      <option key={group.name} value={group.name}>{group.name}</option>
                    ))}
                  </select>
                </div>
                <p style={{ margin: "0 0 8px", fontSize: 13, color: "var(--color-text-secondary)" }}>
                  {teachingAssignments.filter(
                    (a) =>
                      matchesSearch(academicSearch, [a.teacher, a.subject, a.group]) &&
                      (!academicAssignmentGroupFilter || activityBelongsToGroup(a.group, academicAssignmentGroupFilter))
                  ).length}{" "}
                  de {teachingAssignments.length} assignacions
                </p>
                <table className="academic-table academic-table-sticky academic-table-assignments">
                  <thead>
                    <tr>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("teacher", setAcademicSort)}>Professor{sortIndicator("teacher", academicSort)}</th>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("group", setAcademicSort)}>Grup d'alumnes{sortIndicator("group", academicSort)}</th>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("subject", setAcademicSort)}>Assignatura{sortIndicator("subject", academicSort)}</th>
                      <th style={{ cursor: "pointer" }} onClick={() => toggleAcademicSort("weekly_hours", setAcademicSort)}>Hores setmanals{sortIndicator("weekly_hours", academicSort)}</th>
                      <th>Durades de sessió permeses</th>
                      <th>Aula preferida</th>
                      <th>Màx. dies per repartir</th>
                      <th>Consecutiva amb (etiqueta)</th>
                      <th>Horari fix</th>
                      <th title="Dia que es prefereix per a aquesta assignatura (no és obligatori: si no hi ha lloc, es posa un altre dia). Les compartides per GI i GP prefereixen principi o final de dia.">Dia preferit</th>
                      <th>Accions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {applyAcademicSort(
                      teachingAssignments.filter(
                        (a) =>
                          matchesSearch(academicSearch, [a.teacher, a.subject, a.group]) &&
                          (!academicAssignmentGroupFilter || activityBelongsToGroup(a.group, academicAssignmentGroupFilter))
                      ),
                      academicSort
                    )
                      .map((a) => (
                      <tr key={a.id}>
                        <td>
                          {assignmentEdit === a.id ? (
                            <>
                              <TeacherMultiPicker
                                teachers={teachers}
                                value={assignmentEditValues.teacher}
                                onChange={(next) => setAssignmentEditValues({ ...assignmentEditValues, teacher: next })}
                              />
                            </>
                          ) : (
                            a.teacher
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <select
                              value={assignmentEditValues.group}
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, group: event.target.value })}
                            >
                              <option value="">Selecciona un grup</option>
                                {[
                                  ...(a.group && !groups.some((g) => g.name === a.group) ? [{ name: a.group }] : []),
                                  ...groups,
                                ].map((g) => (
                                <option key={g.name} value={g.name}>{g.name}</option>
                              ))}
                            </select>
                          ) : (
                            a.group
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <select
                              value={assignmentEditValues.subject}
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, subject: event.target.value })}
                            >
                              <option value="">Selecciona una assignatura</option>
                              {[
                                ...(a.subject && !academicSubjects.some((s) => s.name === a.subject) ? [{ name: a.subject }] : []),
                                ...availableSubjectOptions,
                              ].map((s) => (
                                <option key={s.name} value={s.name}>{s.name}</option>
                              ))}
                            </select>
                          ) : (
                            a.subject
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <input
                              type="number"
                              step="0.5"
                              value={assignmentEditValues.weekly_hours}
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, weekly_hours: event.target.value })}
                            />
                          ) : (
                            a.weekly_hours
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <input
                              value={assignmentEditValues.allowed_session_lengths}
                              placeholder="2+3"
                              title="Durades de sessió d'aquesta assignació, p. ex. 1,5+1,5"
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, allowed_session_lengths: event.target.value })}
                            />
                          ) : (
                            formatSessionLengths(a.allowed_session_lengths)
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <input
                              value={assignmentEditValues.preferred_room}
                              placeholder="(opcional)"
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, preferred_room: event.target.value })}
                            />
                          ) : (
                            a.preferred_room || "—"
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <input
                              type="number"
                              min="1"
                              style={{ width: 50 }}
                              value={assignmentEditValues.max_session_days}
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, max_session_days: event.target.value })}
                              title="Nombre màxim de dies/sessions en què es pot repartir la durada total (mínim 1h per sessió)"
                            />
                          ) : (
                            a.max_session_days || "—"
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <select
                              style={{ width: 160 }}
                              value={assignmentEditValues.consecutive_group}
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, consecutive_group: event.target.value })}
                              title="Selecciona l'assignatura del mateix grup amb què ha d'anar consecutiva"
                            >
                              <option value="">(cap)</option>
                              {teachingAssignments
                                .filter((other) => other.group === a.group && other.id !== a.id)
                                .map((other) => (
                                  <option key={other.id} value={`${other.subject}::${other.teacher || ""}`}>
                                    {other.subject} · {other.teacher || "Professor no assignat"}
                                  </option>
                                ))}
                            </select>
                          ) : (
                            a.consecutive_group
                              ? consecutiveGroupLabel(a.consecutive_group, a.group, teachingAssignments)
                              : "—"
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <div style={{ display: "flex", gap: 4 }}>
                              <select
                                value={assignmentEditValues.fixed_day}
                                onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, fixed_day: event.target.value })}
                              >
                                <option value="">Sense fixar</option>
                                {DAYS.map((day) => (
                                  <option key={day} value={day}>{day}</option>
                                ))}
                              </select>
                              <select
                                value={assignmentEditValues.fixed_start}
                                onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, fixed_start: event.target.value })}
                                disabled={!assignmentEditValues.fixed_day}
                              >
                                <option value="">Hora</option>
                                {HOURS.map((hour) => (
                                  <option key={hour} value={hour}>{hour}</option>
                                ))}
                              </select>
                            </div>
                          ) : (
                            a.fixed_day && a.fixed_start
                              ? `${a.fixed_day} ${a.fixed_start}`
                              : a.fixed_day
                                ? `${a.fixed_day} (qualsevol hora)`
                                : "—"
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <select
                              value={assignmentEditValues.preferred_day || ""}
                              onChange={(event) => setAssignmentEditValues({ ...assignmentEditValues, preferred_day: event.target.value })}
                            >
                              <option value="">Per defecte</option>
                              <option value="Cap">Cap (sense preferència)</option>
                              {DAYS.map((day) => (
                                <option key={day} value={day}>{day}</option>
                              ))}
                            </select>
                          ) : String(a.preferred_day || "").trim().toLowerCase() === "cap" ? (
                            "Cap (sense preferència)"
                          ) : a.preferred_day ? (
                            a.preferred_day
                          ) : String(a.group || "").split(",").map((part) => part.trim().toLowerCase()).sort().join(",") === "gi,gp" ? (
                            <span className="muted">Principi o final de dia</span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>
                          {assignmentEdit === a.id ? (
                            <>
                              <button onClick={async () => {
                                const payload = {
                                  teacher: assignmentEditValues.teacher,
                                  subject: assignmentEditValues.subject,
                                  group: assignmentEditValues.group,
                                  weekly_hours: parseFloat(assignmentEditValues.weekly_hours) || 0,
                                  fixed_day: assignmentEditValues.fixed_day,
                                  fixed_start: assignmentEditValues.fixed_start,
                                  preferred_day: assignmentEditValues.preferred_day || "",
                                  max_session_days: assignmentEditValues.max_session_days,
                                  consecutive_group: assignmentEditValues.consecutive_group,
                                  allowed_session_lengths: parseSessionLengths(assignmentEditValues.allowed_session_lengths),
                                };
                                const res = await updateAssignment(a.id, payload);
                                if (!res.ok) {
                                  if (res.status === 404) {
                                    await refreshAcademicLists();
                                    alert("L'assignació ja no és al servidor. He actualitzat les dades acadèmiques; si no hi apareix, torna a importar el full.");
                                  } else {
                                    const detail = res.data?.detail;
                                    const reason = typeof detail === "string"
                                      ? detail
                                      : detail ? JSON.stringify(detail) : `HTTP ${res.status}`;
                                    alert(`No s'ha pogut actualitzar l'assignació docent: ${reason}`);
                                  }
                                  return;
                                }
                                setAssignmentEdit(null);
                                await refreshAcademicLists();
                              }}>Desa</button>
                              <button onClick={() => setAssignmentEdit(null)}>Cancel·la</button>
                            </>
                          ) : (
                            <>
                              <button onClick={() => {
                                setAssignmentEdit(a.id);
                                setAssignmentEditValues({
                                  teacher: a.teacher,
                                  subject: a.subject,
                                  group: a.group,
                                  weekly_hours: a.weekly_hours || "",
                                  allowed_session_lengths: formatSessionLengths(a.allowed_session_lengths),
                                  preferred_room: a.preferred_room || "",
                                  fixed_day: a.fixed_day || "",
                                  fixed_start: a.fixed_start || "",
                                  preferred_day: a.preferred_day || "",
                                  max_session_days: a.max_session_days || "",
                                  consecutive_group: resolveConsecutiveGroupValue(a.consecutive_group, a.group, teachingAssignments),
                                });
                              }}>Edita</button>
                              <button onClick={async () => {
                                const res = await deleteAssignment(a.id);
                                if (res.ok) await refreshAcademicLists(); else alert("No s'ha pogut eliminar l'assignació docent.");
                              }}>Elimina</button>
                              {a.merged_from ? (
                                <button
                                  title="Torna a separar en les dues assignacions originals"
                                  onClick={async () => {
                                    const res = await splitMergedAssignment(a.id);
                                    if (res.ok) await refreshAcademicLists(); else alert(res.data?.detail || "No s'ha pogut separar.");
                                  }}
                                >
                                  Separa
                                </button>
                              ) : null}
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                    <tr>
                      <td></td>
                      <td>
                        <TeacherMultiPicker
                          teachers={teachers}
                          value={assignmentDraft.teacher}
                          onChange={(next) => setAssignmentDraft({ ...assignmentDraft, teacher: next })}
                        />
                      </td>
                      <td>
                        <select
                          value={assignmentDraft.group}
                          onChange={(event) => setAssignmentDraft({ ...assignmentDraft, group: event.target.value })}
                        >
                          <option value="">Grup</option>
                          {groups.map((g) => (
                            <option key={g.name} value={g.name}>{g.name}</option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <select
                          value={assignmentDraft.subject}
                          onChange={(event) => {
                            const subjectName = event.target.value;
                            const subjectRecord = academicSubjects.find((subject) => subject.name === subjectName);
                            setAssignmentDraft((current) => {
                              const next = { ...current, subject: subjectName };
                              if (current.weekly_hours === "" && subjectRecord && subjectRecord.weekly_hours != null) {
                                next.weekly_hours = String(subjectRecord.weekly_hours);
                              }
                              return next;
                            });
                          }}
                        >
                          <option value="">Assignatura</option>
                          {availableSubjectOptions.length === 0 && (
                            <option value="" disabled>No hi ha assignatures disponibles</option>
                          )}
                          {availableSubjectOptions.map((s) => (
                            <option key={s.name} value={s.name}>{s.name}</option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <input
                          type="number"
                          step="0.5"
                          value={assignmentDraft.weekly_hours}
                          placeholder="Setmanals"
                          onChange={(event) => setAssignmentDraft({ ...assignmentDraft, weekly_hours: event.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="number"
                          min="1"
                          style={{ width: 50 }}
                          value={assignmentDraft.max_session_days}
                          placeholder="Dies"
                          onChange={(event) => setAssignmentDraft({ ...assignmentDraft, max_session_days: event.target.value })}
                        />
                      </td>
                      <td>
                        <div style={{ display: "flex", gap: 4 }}>
                          <select
                            value={assignmentDraft.fixed_day}
                            onChange={(event) => setAssignmentDraft({ ...assignmentDraft, fixed_day: event.target.value })}
                          >
                            <option value="">Sense fixar</option>
                            {DAYS.map((day) => (
                              <option key={day} value={day}>{day}</option>
                            ))}
                          </select>
                          <select
                            value={assignmentDraft.fixed_start}
                            onChange={(event) => setAssignmentDraft({ ...assignmentDraft, fixed_start: event.target.value })}
                            disabled={!assignmentDraft.fixed_day}
                          >
                            <option value="">Hora</option>
                            {HOURS.map((hour) => (
                              <option key={hour} value={hour}>{hour}</option>
                            ))}
                          </select>
                        </div>
                      </td>
                      <td>
                        <select
                          style={{ width: 160 }}
                          value={assignmentDraft.consecutive_group}
                          onChange={(event) => setAssignmentDraft({ ...assignmentDraft, consecutive_group: event.target.value })}
                          title="Selecciona l'assignatura del mateix grup amb què ha d'anar consecutiva"
                        >
                          <option value="">(cap)</option>
                          {teachingAssignments
                            .filter((other) => other.group === assignmentDraft.group)
                            .map((other) => (
                              <option key={other.id} value={`${other.subject}::${other.teacher || ""}`}>
                                {other.subject} · {other.teacher || "Professor no assignat"}
                              </option>
                            ))}
                        </select>
                      </td>
                      <td>
                        <select
                          value={assignmentDraft.preferred_day || ""}
                          onChange={(event) => setAssignmentDraft({ ...assignmentDraft, preferred_day: event.target.value })}
                          title="Dia que es prefereix (no obligatori)"
                        >
                          <option value="">Per defecte</option>
                          <option value="Cap">Cap (sense preferència)</option>
                          {DAYS.map((day) => (
                            <option key={day} value={day}>{day}</option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <button onClick={async () => {
                          if (!assignmentDraft.teacher || !assignmentDraft.subject || !assignmentDraft.group) {
                            alert("Cal indicar professor, assignatura i grup");
                            return;
                          }
                          const res = await createAssignment({
                            teacher: assignmentDraft.teacher,
                            subject: assignmentDraft.subject,
                            group: assignmentDraft.group,
                            weekly_hours: parseFloat(assignmentDraft.weekly_hours) || 0,
                            fixed_day: assignmentDraft.fixed_day,
                            fixed_start: assignmentDraft.fixed_start,
                            preferred_day: assignmentDraft.preferred_day || "",
                            max_session_days: assignmentDraft.max_session_days,
                            consecutive_group: assignmentDraft.consecutive_group,
                          });
                          if (res.ok) {
                            setAssignmentDraft({ teacher: "", subject: "", group: "", weekly_hours: "", fixed_day: "", fixed_start: "", preferred_day: "", max_session_days: "", consecutive_group: "" });
                            await refreshAcademicLists();
                          } else {
                            alert(res.data?.detail || "No s'ha pogut crear l'assignació docent.");
                          }
                        }}>Afegeix</button>
                      </td>
                    </tr>
                  </tbody>
                </table>
                </>
                )}
              </div>
            )}
          </div>
        </section>
      )}
      {isGenerating && (
        <div className="notice">
          {optimizeJob?.message || "Generant proposta"}… {Math.round((optimizeJob?.progress || 0) * 100)} %
          {" · temps: "}{Math.floor((optimizeJob?.elapsed || 0) / 60)}:{String((optimizeJob?.elapsed || 0) % 60).padStart(2, "0")} min
          <progress value={optimizeJob?.progress || 0} max="1" style={{ width: "100%" }} />
          <button type="button" onClick={() => fetch(`${API_URL}/scheduler/optimize/stop`, { method: "POST" })}>
            Atura i fes servir el millor
          </button>
        </div>
      )}

      {currentScreen === "timetable" && (
      <section className="scheduler-layout">
        <div className="timetable-controls">
          <div className="timetable-toolbar">
            <div className="group-tabs" role="tablist" aria-label="Student groups">
              {timetableGroupOptions.map((group) => (
                <button
                  key={group.name}
                  type="button"
                  className={selectedGroup === group.name ? "group-tab group-tab--active" : "group-tab"}
                  onClick={() => { setSelectedGroup(group.name); setTeacherFilter(""); setRoomFilter(""); }}
                >
                  {group.name}
                </button>
              ))}
            </div>

            <div className="timetable-filter">
              <label>
                Professor
                <select
                  value={teacherFilter}
                  onChange={(event) => {
                    setTeacherFilter(event.target.value);
                    if (event.target.value) { setSelectedGroup(""); setRoomFilter(""); }
                  }}
                  disabled={isFetchingEntities}
                >
                  <option value="">Tots</option>
                  {teachers.map((teacher) => (
                    <option key={teacher.name} value={teacher.name}>
                      {teacher.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Aula
                <select
                  value={roomFilter}
                  onChange={(event) => {
                    setRoomFilter(event.target.value);
                    if (event.target.value) { setSelectedGroup(""); setTeacherFilter(""); }
                  }}
                  disabled={isFetchingEntities}
                >
                  <option value="">Totes</option>
                  {rooms.map((room) => (
                    <option key={room.name} value={room.name}>
                      {room.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>

          {selectedGroupTutorInfo && (
            <div className="group-tutor-summary">
              <strong>Tutor/a: {selectedGroupTutorInfo.tutor}</strong>
              {!selectedGroupTutorInfo.isPfiGroup && (
                <span>
                  {" · "}Tutoria (no lectiva): {selectedGroupTutorInfo.tutoringSlots.length
                    ? selectedGroupTutorInfo.tutoringSlots.join(" · ")
                    : "pendent d'assignar"}
                </span>
              )}
            </div>
          )}

          <div className="timetable" aria-label="Horari">
          <div className="corner-cell" style={{ gridColumn: 1, gridRow: 1 }} />

          {DAYS.map((day, dayIndex) => (
            <div key={day} className="day-header" style={{ gridColumn: dayIndex + 2, gridRow: 1 }}>
              {day}
            </div>
          ))}

          {HOURS.map((hour, hourIndex) => (
            <React.Fragment key={hour}>
              <div
                className={`hour-cell${hour === "21:30" ? " hour-cell--end" : ""}`}
                style={{ gridColumn: 1, gridRow: hourIndex + 2 }}
              >
                <span>{hour}</span>
                {hour === "21:30" && <small>final</small>}
              </div>

              {DAYS.map((day, dayIndex) => {
                const key = `${day}-${hour}`;
                const isDropTarget = dropTarget === key;
                const dropTargetClass = isDropTarget
                  ? (dropPreviewValid ? "slot slot--target slot--target-valid" : "slot slot--target slot--target-invalid")
                  : "slot";

                return (
                  <div
                    key={key}
                    className={dropTargetClass}
                    style={{ gridColumn: dayIndex + 2, gridRow: hourIndex + 2 }}
                    onDragOver={(event) => handleDragOver(event, day, hour)}
                    onDragLeave={() => {
                      setDropTarget(null);
                      setDropPreviewValid(true);
                    }}
                    onDrop={(event) => handleDrop(event, day, hour)}
                    onDoubleClick={() => handleAddManualActivityAt(day, hour)}
                    title="Doble clic per afegir una hora manual (p.ex. Tutoria)"
                  />
                );
              })}
            </React.Fragment>
          ))}

          {dayLayoutBlocks.map((block) => {
            const dayCol = DAYS.indexOf(block.day);
            if (dayCol === -1) {
              return null;
            }

            const totalColumns = block.totalColumns || 1;
            const widthPercent = 100 / totalColumns;
            const leftPercent = widthPercent * block.column;

            return (
              <div
                key={block.slotKey}
                className={`slot-activities${block.activities.length > 1 ? " slot-activities--quarter-pair" : ""}`}
                style={{
                  gridColumn: dayCol + 2,
                  gridRow: `${block.hourRow + 2} / span ${block.rowSpan}`,
                  ...(totalColumns > 1
                    ? { width: `${widthPercent}%`, marginLeft: `${leftPercent}%` }
                    : null),
                  ...(block.activities.length > 1
                    ? { gridTemplateRows: `repeat(${block.rowSpan}, minmax(0, 1fr))` }
                    : null),
                }}
              >
                {block.activities.map((activity) =>
                  renderActivity(activity, block.activities.length > 1 ? block.rowSpan : 0)
                )}
              </div>
            );
          })}
        </div>
      </div>

        <aside className="side-panel">
          <section className="sidebar-tools">
            <h2>Descàrrega i grup</h2>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <button
                type="button"
                style={{ flex: "1 1 auto" }}
                onClick={downloadScheduleExport}
                title="Descarrega un PDF amb l'horari de cada grup, professor i aula"
              >
                ⬇️ Descarrega horaris
              </button>
              <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontWeight: "normal" }} title="Imprimeix el DNI de cada professor a la seva pàgina del PDF">
                <input type="checkbox" checked={pdfShowDni} onChange={(event) => setPdfShowDni(event.target.checked)} />
                DNI al PDF
              </label>
            </div>
              {selectedGroup ? (
                <button
                  type="button"
                  className={groupRestrictionDraft.locked ? "primary" : ""}
                  style={{ width: "100%" }}
                  onClick={() => toggleGroupLock(selectedGroup, !groupRestrictionDraft.locked)}
                  disabled={isSavingGroupRestrictions}
                  title="Manté aquest grup a la mateixa posició quan es torni a generar l'horari"
                >
                  {groupRestrictionDraft.locked ? "🔒 Horari bloquejat" : "🔓 Bloqueja horari"}
                </button>
              ) : null}
              {selectedGroup ? (
            <div style={{ display: "flex", gap: 3, alignItems: "center", marginLeft: 0 }}>
              <span style={{ fontSize: 12, color: "#667085" }}>Descans:</span>
              {DAYS.map((day) => {
                const isActive = groupBreakDays.has(day);
                return (
                  <button
                    key={day}
                    type="button"
                    onClick={() => toggleGroupBreak(day)}
                    disabled={isLoading || isSaving || isGenerating || isTogglingBreak}
                    title={`Descans ${day} per ${selectedGroup} (desplaça 30 min les classes posteriors per obrir un forat, entre 1h després de començar i 1h30 abans d'acabar)`}
                    style={{
                      padding: "0 6px",
                      background: isActive ? "#2f6f73" : "#ffffff",
                      color: isActive ? "#ffffff" : "#1f2937",
                    }}
                  >
                    {dayAbbr(day)}
                  </button>
                );
              })}
            </div>
          ) : null}
          </section>


          <details className="sidebar-section">
            <summary><h2>Dades acadèmiques</h2></summary>

            {!academicSummary ? (
              <p className="muted">Encara no hi ha dades acadèmiques importades.</p>
            ) : (
              <div className="academic-metrics-grid">
                <div className="proposal-metric">
                  <span className="metric-label">Professors</span>
                  <strong>{academicSummary.teachers ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Grups</span>
                  <strong>{academicSummary.groups ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Assignatures</span>
                  <strong>{academicSummary.subjects ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Assignacions docents</span>
                  <strong>{academicSummary.teaching_assignments ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Hores/setmana</span>
                  <strong>{academicSummary.weekly_teaching_hours ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Restriccions</span>
                  <strong>{academicSummary.restrictions ?? 0}</strong>
                </div>
              </div>
            )}
          </details>

          <details className="sidebar-section" open={Boolean(proposal)}>
            <summary><h2>Proposta generada</h2></summary>

            {proposals && proposals.length > 0 && (
              <label style={{ alignItems: "center", display: "flex", fontSize: 13, gap: 8, margin: "4px 0 10px" }}>
                <span style={{ color: "var(--color-text-secondary)" }}>Proposta</span>
                <select
                  value={selectedProposalId || ""}
                  onChange={(e) => setSelectedProposalId(e.target.value)}
                  style={{ flex: 1, minWidth: 0 }}
                >
                  {proposals.map((p) => (
                    <option key={p.id} value={p.id}>
                      {`${p.id} · score ${Math.round(p.score || 0)}${
                        (p.unjoined_consecutive || []).length ? ` · ${(p.unjoined_consecutive || []).length} parella(es) sense ajuntar` : ""
                      }`}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {!proposal ? (
              <p className="muted">Encara no s'ha generat cap proposta.</p>
            ) : (
              <div className="proposal-summary">
                <div className="proposal-metric">
                  <span className="metric-label">Puntuació</span>
                  <strong>{proposal.score ?? "-"}</strong>
                </div>
                {(proposal.unjoined_consecutive || []).length > 0 && (
                  <div className="proposal-metric" style={{ gridColumn: "1 / -1" }}>
                    <span className="metric-label">
                      ⚠ Parelles «Consecutiva amb» sense ajuntar ({proposal.unjoined_consecutive.length})
                    </span>
                    <ul style={{ margin: "4px 0 0", paddingLeft: 18, fontSize: 12 }}>
                      {proposal.unjoined_consecutive.map((pair) => (
                        <li key={pair}>{pair}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {proposal.preferred_day_misses > 0 && (
                  <div className="proposal-metric" style={{ gridColumn: "1 / -1" }}>
                    <span className="metric-label">Classes fora del seu dia preferit</span>
                    <strong>{proposal.preferred_day_misses}</strong>
                  </div>
                )}
                <button
                  type="button"
                  onClick={acceptProposal}
                  disabled={
                    isAccepting
                    || isGenerating
                    || isSaving
                    || (generationStats?.unscheduled_activities_total ?? 0) > 0
                  }
                >
                  {isAccepting ? "Acceptant..." : "Accepta proposta"}
                </button>
                <div className="academic-metrics-grid">
                <div className="proposal-metric">
                  <span className="metric-label">Activitats</span>
                  <strong>{proposal.activities?.length ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Conflictes</span>
                  <strong>{proposal.conflicts?.length ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Fixes reutilitzades</span>
                  <strong>{generationStats?.fixed_activities_total ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Activitats per ubicar</span>
                  <strong>{generationStats?.floating_activities_total ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Sense franja</span>
                  <strong>{generationStats?.unscheduled_activities_total ?? 0}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Forats professorat</span>
                  <strong>{proposal.gaps ? `${proposal.gaps.teacher_hours.toLocaleString("ca")} h` : "–"}</strong>
                </div>
                <div className="proposal-metric">
                  <span className="metric-label">Forats grups</span>
                  <strong>{proposal.gaps ? `${proposal.gaps.group_hours.toLocaleString("ca")} h` : "–"}</strong>
                </div>
                </div>
                {proposal.gaps ? (
                  <details>
                    <summary>Detall dels forats</summary>
                    {[["Professorat", proposal.gaps.teachers], ["Grups", proposal.gaps.groups]].map(([title, rows]) => (
                      <p key={title}>
                        <strong>{title}: </strong>
                        {rows.length
                          ? rows.map((row) => `${row.name} ${row.hours.toLocaleString("ca")} h`).join(" · ")
                          : "cap forat"}
                      </p>
                    ))}
                  </details>
                ) : null}
                {proposal.warnings?.length ? (
                  <div className="proposal-warning-box" id="incidents-panel">
                    <strong>⚠️ Incidències de generació ({proposal.warnings.length})</strong>
                    <div
                      className="incidents-grid"
                      style={{
                        display: "grid",
                        gap: "12px",
                        gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
                        marginTop: "10px",
                      }}
                    >
                      {proposal.warnings.map((warning, index) => {
                        if (typeof warning === "string") {
                          const style = INCIDENT_SEVERITY_STYLES.error;
                          return (
                            <article
                              key={index}
                              className="incident-card"
                              style={{
                                background: style.background,
                                borderLeft: `4px solid ${style.border}`,
                                borderRadius: "8px",
                                padding: "12px 14px",
                              }}
                            >
                              <span style={{ color: style.text }}>{warning}</span>
                            </article>
                          );
                        }

                        // "No s'ha pogut col·locar" és sempre un bloqueig de generació,
                        // per això es classifica com a error. Si en el futur el backend
                        // distingeix bloquejants d'advertències toves, es pot fer servir
                        // classifyConflictSeverity(warning) igual que a les incidències.
                        const style = INCIDENT_SEVERITY_STYLES.error;

                        return (
                          <article
                            key={index}
                            className="incident-card"
                            draggable={Boolean(warning.id)}
                            onDragStart={(event) => warning.id && handleDragStart(event, warning.id)}
                            onDragEnd={() => { setDraggedActivityId(null); setDropPreviewValid(true); }}
                            title={warning.id ? "Arrossega-la fins al calendari per col·locar-la" : undefined}
                            style={{
                              cursor: warning.id ? "grab" : "default",
                              background: style.background,
                              borderLeft: `4px solid ${style.border}`,
                              borderRadius: "8px",
                              padding: "12px 14px",
                              display: "flex",
                              flexDirection: "column",
                              gap: "6px",
                            }}
                          >
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" }}>
                              <strong style={{ color: style.text }}>
                                {warning.subject || "Assignatura desconeguda"}
                              </strong>
                              <span
                                style={{
                                  fontSize: "0.75rem",
                                  fontWeight: 600,
                                  color: style.text,
                                  background: "rgba(255,255,255,0.65)",
                                  borderRadius: "999px",
                                  padding: "2px 10px",
                                  whiteSpace: "nowrap",
                                }}
                              >
                                {style.label}
                              </span>
                            </div>

                            <div
                              style={{
                                fontSize: "0.85rem",
                                color: "#333",
                                display: "grid",
                                gridTemplateColumns: "auto 1fr",
                                gap: "2px 8px",
                              }}
                            >
                              <span className="muted">Professor</span>
                              <span>{warning.teacher || "—"}</span>
                              <span className="muted">Grup</span>
                              <span>{warning.group || "—"}</span>
                              <span className="muted">Durada</span>
                              <span>{warning.duration} blocs</span>
                            </div>

                            {warning.reason && (
                              <span style={{ color: style.text }}>{warning.reason}</span>
                            )}

                            {warning.constraints?.length > 0 && (
                              <div style={{ fontSize: "0.8rem" }}>
                                <span className="muted">Tipus de restricció</span>
                                <ul style={{ margin: "2px 0 0", paddingLeft: "18px" }}>
                                  {warning.constraints.map((c) => (
                                    <li key={c}>{c}</li>
                                  ))}
                                </ul>
                              </div>
                            )}

                            <div>
                              <button
                                type="button"
                                onClick={() => fetchSuggestions(warning.id)}
                                disabled={suggestionsByActivity[warning.id]?.loading}
                                style={{
                                  fontSize: "0.8rem",
                                  padding: "4px 10px",
                                  borderRadius: "6px",
                                  border: `1px solid ${style.border}`,
                                  background: "white",
                                  color: style.text,
                                  cursor: "pointer",
                                }}
                              >
                                {suggestionsByActivity[warning.id]?.loading ? "Cercant..." : "Suggereix franges"}
                              </button>

                              {suggestionsByActivity[warning.id]?.slots.length > 0 && (
                                <div style={{ display: "flex", flexWrap: "wrap", gap: "6px", marginTop: "8px" }}>
                                  {suggestionsByActivity[warning.id].slots.map((slot, slotIndex) => (
                                    <button
                                      key={slotIndex}
                                      type="button"
                                      onClick={() => moveActivity(warning.id, slot.day, slot.start)}
                                      style={{
                                        fontSize: "0.8rem",
                                        padding: "4px 10px",
                                        borderRadius: "6px",
                                        border: "1px solid #ccc",
                                        background: "#f5f5f5",
                                        cursor: "pointer",
                                      }}
                                    >
                                      {slot.day} {slot.start}
                                    </button>
                                  ))}
                                </div>
                              )}

                              {suggestionsByActivity[warning.id] &&
                                !suggestionsByActivity[warning.id].loading &&
                                suggestionsByActivity[warning.id].slots.length === 0 && (
                                  <div style={{ fontSize: "0.8rem", marginTop: "6px", color: style.text }}>
                                    Cap franja disponible.
                                  </div>
                                )}

                              <div style={{ marginTop: "8px" }}>
                                <button
                                  type="button"
                                  onClick={() => fetchRoomOptions(warning.id)}
                                  disabled={roomOptionsByActivity[warning.id]?.loading}
                                  title="Cerca franges on només estorben 1 o 2 classes que es poden moure a un altre lloc vàlid"
                                  style={{
                                    fontSize: "0.8rem",
                                    padding: "4px 10px",
                                    borderRadius: "6px",
                                    border: `1px solid ${style.border}`,
                                    background: "white",
                                    color: style.text,
                                    cursor: "pointer",
                                  }}
                                >
                                  {roomOptionsByActivity[warning.id]?.loading ? "Cercant..." : "Fer lloc movent altres classes"}
                                </button>

                                {roomOptionsByActivity[warning.id]?.options?.map((option, optionIndex) => (
                                  <div
                                    key={optionIndex}
                                    style={{ border: "1px solid #ccc", borderRadius: "6px", marginTop: "6px", padding: "6px 8px", background: "#fafafa", fontSize: "0.8rem" }}
                                  >
                                    <strong>{option.day} {option.start}</strong>
                                    <ul style={{ margin: "4px 0", paddingLeft: "18px" }}>
                                      {option.moves.map((move) => (
                                        <li key={move.activity_id}>
                                          Moure «{move.subject}» ({move.group}) de {move.from.day} {move.from.start} a {move.to.day} {move.to.start}
                                        </li>
                                      ))}
                                    </ul>
                                    <button
                                      type="button"
                                      onClick={() => applyRoomOption(warning.id, option)}
                                      disabled={isSaving}
                                      style={{ fontSize: "0.8rem", padding: "3px 10px", borderRadius: "6px", border: "1px solid #888", background: "white", cursor: "pointer" }}
                                    >
                                      Aplica
                                    </button>
                                  </div>
                                ))}

                                {roomOptionsByActivity[warning.id] &&
                                  !roomOptionsByActivity[warning.id].loading &&
                                  roomOptionsByActivity[warning.id].options.length === 0 && (
                                    <div style={{ fontSize: "0.8rem", marginTop: "6px", color: style.text }}>
                                      Cap opció movent una o dues classes: les tardes d'aquests grups són massa plenes. Caldria alliberar hores o fer més flexibles els horaris.
                                    </div>
                                  )}
                              </div>
                            </div>
                          </article>
                        );
                      })}
                    </div>
                  </div>
                ) : null}
              </div>
            )}
          </details>

          <details className="sidebar-section" open={conflicts.length > 0}>
            <summary><h2>⚠️ Incidències {conflicts.length > 0 ? `(${conflicts.length})` : ""}</h2></summary>

            {conflicts.length === 0 ? (
              <p className="muted">Cap incidència detectada.</p>
            ) : (
              <div
                className="incidents-grid"
                style={{
                  display: "grid",
                  gap: "12px",
                  gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
                }}
              >
                {conflicts.map((conflict, index) => {
                  const severity = classifyConflictSeverity(conflict);
                  const style = INCIDENT_SEVERITY_STYLES[severity];
                  const relatedActivities = resolveConflictActivities(conflict, activities);
                  const subjectLabel = formatConflictField(relatedActivities.map((activity) => activity.subject));
                  const groupLabel = formatConflictField(relatedActivities.map((activity) => activity.group));
                  const roomLabel = formatConflictField(relatedActivities.map((activity) => activity.room));
                  const teacherLabel =
                    conflict.teacher || formatConflictField(relatedActivities.map((activity) => activity.teacher));

                  return (
                    <article
                      key={`${conflict.type}-${index}`}
                      className="incident-card"
                      style={{
                        background: style.background,
                        borderLeft: `4px solid ${style.border}`,
                        borderRadius: "8px",
                        padding: "12px 14px",
                        display: "flex",
                        flexDirection: "column",
                        gap: "6px",
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" }}>
                        <strong style={{ color: style.text }}>{conflict.type}</strong>
                        <span
                          style={{
                            fontSize: "0.75rem",
                            fontWeight: 600,
                            color: style.text,
                            background: "rgba(255,255,255,0.65)",
                            borderRadius: "999px",
                            padding: "2px 10px",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {style.label}
                        </span>
                      </div>

                      <span>{conflict.message}</span>

                      <div
                        style={{
                          fontSize: "0.85rem",
                          color: "#333",
                          display: "grid",
                          gridTemplateColumns: "auto 1fr",
                          gap: "2px 8px",
                        }}
                      >
                        {subjectLabel && (
                          <>
                            <span className="muted">Assignatura</span>
                            <span>{subjectLabel}</span>
                          </>
                        )}
                        {teacherLabel && (
                          <>
                            <span className="muted">Professor</span>
                            <span>{teacherLabel}</span>
                          </>
                        )}
                        {groupLabel && (
                          <>
                            <span className="muted">Grup</span>
                            <span>{groupLabel}</span>
                          </>
                        )}
                        {roomLabel && (
                          <>
                            <span className="muted">Aula</span>
                            <span>{roomLabel}</span>
                          </>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </details>

          <details className="sidebar-section" open={displayedUnscheduledActivities.length > 0}>
            <summary><h2>⚠️ Sense franja {displayedUnscheduledActivities.length > 0 ? `(${displayedUnscheduledActivities.length})` : ""}</h2></summary>

            {displayedUnscheduledActivities.length === 0 ? (
              <p className="muted">Cap activitat pendent.</p>
            ) : (
              <div className="unscheduled-list">
                {displayedUnscheduledActivities.map((activity) => (
                  <article
                    key={activity.id}
                    className="unscheduled-card"
                    draggable={Boolean(proposal)}
                    onDragStart={(event) => handleDragStart(event, activity.id)}
                    onDragEnd={() => {
                      setDraggedActivityId(null);
                      setDropTarget(null);
                      setDropPreviewValid(true);
                    }}
                  >
                    <strong>{activity.subject}</strong>
                    <span>{activity.teacher || "Professor pendent"}</span>
                    <small>
                      {activity.group || "Grup sense etiqueta"}
                      {activity.duration ? ` · ${activity.duration} blocs` : ""}
                    </small>
                    {activity.reason ? <p>{activity.reason}</p> : null}
                    {proposal ? <p>Arrossega-la a una franja per provar d'ubicar-la.</p> : null}
                  </article>
                ))}
              </div>
            )}
          </details>

          <details className="sidebar-section" open={Boolean(isLoadingExplanation || explanationError || selectedExplanation)}>
            <summary><h2>Explicació activitat</h2></summary>

            {isLoadingExplanation ? (
              <p className="muted">Carregant explicació…</p>
            ) : explanationError ? (
              <p className="muted">{explanationError}</p>
            ) : !selectedExplanation ? (
              <p className="muted">Selecciona "Info" en una activitat per veure el motiu de la seva ubicació.</p>
            ) : (
              <div className="explanation-panel">
                {(() => {
                  const explainedActivity = activities.find(
                    (activity) => activity.id === selectedExplanation.activity_id
                  );
                  if (!explainedActivity) return null;
                  return (
                    <div style={{ marginBottom: 12 }}>
                      <strong style={{ fontSize: "1.05rem" }}>{explainedActivity.subject}</strong>
                      <div className="muted" style={{ fontSize: "0.85rem", marginTop: 4 }}>
                        {explainedActivity.teacher || "Professor pendent"} · {explainedActivity.group || "Grup sense etiqueta"}
                        {explainedActivity.room ? ` · ${explainedActivity.room}` : ""}
                      </div>
                      <div className="muted" style={{ fontSize: "0.85rem" }}>
                        {explainedActivity.day} · {explainedActivity.start}
                      </div>
                    </div>
                  );
                })()}
                <div className="proposal-metric">
                  <span className="metric-label">Contribució local</span>
                  <strong>{selectedExplanation.score_contribution ?? "-"}</strong>
                </div>

                <h3>Restriccions satisfetes</h3>
                {selectedExplanation.satisfied_constraints?.length ? (
                  <ul className="conflict-list">
                    {selectedExplanation.satisfied_constraints.map((item) => (
                      <li key={item}>
                        <strong>{item}</strong>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="muted">No hi ha dades.</p>
                )}

                <h3>Preferències vulnerades</h3>
                {selectedExplanation.violated_preferences?.length ? (
                  <ul className="conflict-list">
                    {selectedExplanation.violated_preferences.map((item) => (
                      <li key={item}>
                        <strong>{item}</strong>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="muted">Cap preferència vulnerada.</p>
                )}

                <h3>Resum</h3>
                <p className="muted">{selectedExplanation.human_readable_explanation}</p>
              </div>
            )}
          </details>
        </aside>
      </section>
      )}

      {activityRestrictionDraft && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.45)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
          }}
          onClick={() => setActivityRestrictionDraft(null)}
        >
          <div
            style={{
              background: "white",
              borderRadius: 10,
              padding: 24,
              minWidth: 320,
              maxWidth: 420,
              boxShadow: "0 12px 32px rgba(0,0,0,0.25)",
            }}
            onClick={(event) => event.stopPropagation()}
          >
            <h3 style={{ marginTop: 0 }}>{activityRestrictionDraft.subject}</h3>
            <div className="muted" style={{ marginBottom: 12 }}>
              {activityRestrictionDraft.teacher || "Professor pendent"} · {activityRestrictionDraft.group || "Grup sense etiqueta"}
            </div>
            <div style={{ marginBottom: 16 }}>
              <span className="metric-label">Hores setmanals</span>
              <div><strong>{activityRestrictionDraft.weekly_hours}</strong></div>
            </div>

            <label style={{ display: "block", marginBottom: 10 }}>
              Màxim de dies per repartir
              <input
                type="text"
                value={activityRestrictionDraft.max_session_days}
                onChange={(event) =>
                  setActivityRestrictionDraft({ ...activityRestrictionDraft, max_session_days: event.target.value })
                }
                style={{ display: "block", width: "100%", marginTop: 4, padding: "6px 8px" }}
              />
            </label>

            <label style={{ display: "block", marginBottom: 10 }}>
              Dia fix
              <input
                type="text"
                placeholder="p. ex. Dilluns"
                value={activityRestrictionDraft.fixed_day}
                onChange={(event) =>
                  setActivityRestrictionDraft({ ...activityRestrictionDraft, fixed_day: event.target.value })
                }
                style={{ display: "block", width: "100%", marginTop: 4, padding: "6px 8px" }}
              />
            </label>

            <label style={{ display: "block", marginBottom: 16 }}>
              Hora fixa
              <input
                type="text"
                placeholder="p. ex. 9:00"
                value={activityRestrictionDraft.fixed_start}
                onChange={(event) =>
                  setActivityRestrictionDraft({ ...activityRestrictionDraft, fixed_start: event.target.value })
                }
                style={{ display: "block", width: "100%", marginTop: 4, padding: "6px 8px" }}
              />
            </label>

            <div style={{ display: "flex", gap: 8 }}>
              <button type="button" onClick={saveActivityRestrictionPopup} disabled={isSavingActivityRestriction}>
                {isSavingActivityRestriction ? "Desant..." : "Desa"}
              </button>
              <button type="button" onClick={() => setActivityRestrictionDraft(null)} disabled={isSavingActivityRestriction}>
                Cancel·la
              </button>
            </div>
          </div>
        </div>
      )}

      {showAssistantChat && (
        <div
          style={{
            position: "fixed",
            bottom: 20,
            right: 20,
            width: 440,
            maxWidth: "calc(100vw - 40px)",
            maxHeight: "80vh",
            display: "flex",
            flexDirection: "column",
            background: "white",
            borderRadius: 10,
            boxShadow: "0 12px 32px rgba(0,0,0,0.25)",
            zIndex: 900,
            overflow: "hidden",
          }}
        >
          <div
            style={{
              padding: "10px 14px",
              background: "#263447",
              color: "white",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
            }}
          >
            <strong>🤖 Assistent</strong>
            <button
              type="button"
              onClick={() => setShowAssistantChat(false)}
              style={{ background: "none", border: "none", color: "white", cursor: "pointer", fontSize: "1rem" }}
            >
              ✕
            </button>
          </div>

          {assistantStatus && assistantStatus.configured === false && (
            <div
              style={{ background: "#fff4e5", color: "#8a4b00", padding: "8px 12px", fontSize: "0.8rem" }}
            >
              {ASSISTANT_ERROR_MESSAGES[assistantStatus.error] || assistantStatus.detail}
            </div>
          )}

          <div style={{ flex: 1, overflowY: "auto", padding: 12, display: "flex", flexDirection: "column", gap: 8 }}>
            {assistantMessages.length === 0 && (
              <>
                <p className="muted" style={{ fontSize: "0.85rem" }}>
                  Puc consultar l'horari, analitzar-lo i proposar canvis. Els canvis només s'apliquen si prems
                  "Aplica". Per exemple: "Per què 2n COM acaba tan tard el divendres?" o "Mou Mitjans de 1r APGI a
                  un dia amb menys hores".
                </p>
                {ASSISTANT_SUGGESTIONS.map((suggestion) => (
                  <button
                    key={suggestion}
                    type="button"
                    disabled={isAssistantThinking}
                    onClick={() => sendAssistantText(suggestion)}
                    style={{ textAlign: "left", fontSize: "0.8rem", padding: "6px 8px" }}
                  >
                    {suggestion}
                  </button>
                ))}
              </>
            )}
            {assistantMessages.map((msg, index) => (
              <div
                key={index}
                style={{
                  alignSelf: msg.role === "user" ? "flex-end" : "flex-start",
                  maxWidth: "92%",
                  display: "flex",
                  flexDirection: "column",
                  gap: 6,
                }}
              >
                <div
                  style={{
                    background: msg.role === "user" ? "#263447" : msg.isError ? "#fdecea" : "#f0f0f0",
                    color: msg.role === "user" ? "white" : msg.isError ? "#b71c1c" : "black",
                    borderRadius: 8,
                    padding: "8px 12px",
                    fontSize: "0.85rem",
                    whiteSpace: "pre-wrap",
                  }}
                >
                  {msg.text}
                </div>
                {(msg.actions || []).map((action) => (
                  <div
                    key={action.id}
                    style={{
                      border: "1px solid #c9d3e0",
                      borderRadius: 8,
                      padding: "8px 10px",
                      fontSize: "0.8rem",
                      background:
                        action.status === "applied" ? "#e8f5e9" : action.status === "failed" ? "#fdecea" : "#f7f9fc",
                    }}
                  >
                    <div style={{ marginBottom: 6 }}>{action.description}</div>
                    {action.status === "pending" && (
                      <div style={{ display: "flex", gap: 6 }}>
                        <button type="button" onClick={() => applyAssistantAction(action.id)}>
                          ✅ Aplica
                        </button>
                        <button type="button" onClick={() => discardAssistantAction(action.id)}>
                          Descarta
                        </button>
                      </div>
                    )}
                    {action.status === "applying" && <span className="muted">Aplicant...</span>}
                    {action.status === "applied" && <strong style={{ color: "#2e7d32" }}>Aplicat ✔</strong>}
                    {action.status === "discarded" && <span className="muted">Descartat</span>}
                    {action.status === "failed" && <span style={{ color: "#b71c1c" }}>{action.message}</span>}
                  </div>
                ))}
              </div>
            ))}
            {isAssistantThinking && (
              <div className="muted" style={{ fontSize: "0.85rem" }}>
                Pensant...
              </div>
            )}
          </div>

          <div style={{ display: "flex", gap: 6, padding: 10, borderTop: "1px solid #eee" }}>
            <input
              type="text"
              value={assistantInput}
              onChange={(event) => setAssistantInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") sendAssistantMessage();
              }}
              placeholder="Pregunta o demana un canvi..."
              disabled={isAssistantThinking}
              style={{ flex: 1, padding: "6px 8px" }}
            />
            <button type="button" onClick={sendAssistantMessage} disabled={isAssistantThinking || !assistantInput.trim()}>
              Envia
            </button>
          </div>
        </div>
      )}
    </main>
  );
}
