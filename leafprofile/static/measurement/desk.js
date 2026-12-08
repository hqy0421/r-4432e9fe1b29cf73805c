import {Measurements} from "./pictures.js";
import {Envelope} from "./envelope.js";
import {Overlay} from "./overlay.js";
import {SheetArchive} from "./archive.js";
import {get, id, parseStations, pick, send} from "./ui.js";

const query = id("query");
const sheet = id("store-sheet");
const tabs = [...id("views").querySelectorAll("[data-view]")];
const panels = [...document.querySelectorAll("[data-pane]")];
let sourceChoices;
let previewSeq = 0;
let visibleRequest = null;
let lastPreview = null;
let saving = false;

function notify(message, error = false) {
  id("notice").textContent = message;
  id("notice").classList.toggle("bad", error);
}

function show(target) {
  for (const panel of panels) panel.hidden = panel.id !== target;
  for (const tab of tabs) {
    if (tab.dataset.view === target) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
}

function setup(unit) {
  const fields = query.elements;
  const kind = fields[unit + "_kind"].value;
  const selector = fields[unit + "_key"];
  const scale = fields[unit + "_length"];
  return {kind, selector, scale};
}

function customize(side) {
  const {kind, selector, scale} = setup(side);
  const from = sourceChoices[kind] ?? [];
  pick(selector, [["", "请选择原图"], ...from.map(item => [item.id, item.title])], selector.value);
  selector.required = Boolean(kind);
  selector.disabled = !kind;
  scale.disabled = !kind;
}

function sideQuery(name) {
  const {kind, selector, scale} = setup(name);
  if (!kind) return null;
  if (!selector.value) throw new Error((name === "first" ? "左" : "右") + "边还未选原图。");
  return {kind, key: selector.value, scale_mm: scale.value ? scale.valueAsNumber : null};
}

function readChoice() {
  return {first: sideQuery("first"), second: sideQuery("second"),
          stations: parseStations(query.elements.stations.value)};
}

function selectedKindKey(side) {
  const fields = query.elements;
  const kind = fields[side + "_kind"].value;
  const key = fields[side + "_key"].value;
  return {kind, key};
}

function heldSketches() {
  // A case/reference/trial sketch is held until its orientation is confirmed. The
  // source list does not carry orientation, so the preview response is the source
  // of truth; before any preview we cannot know and rely on the server guard.
  const held = [];
  if (lastPreview) for (const side of ["first", "second"]) {
    const item = lastPreview[side];
    if (item && item.orientation === "unknown") held.push(item.title);
  }
  return held;
}

function reflectOrientationGuard() {
  const held = heldSketches();
  const warning = id("orientation-warning");
  warning.hidden = held.length === 0;
  warning.textContent = held.length
    ? "「" + held.join("、") + "」的实际叶基尚未确认：当前只给基尖长归一的几何预览，不能录入实尺，也不能保存或导出正式测量表。请先回「叶形辨识台」确认实际叶基。"
    : "";
  const blocked = held.length > 0;
  for (const side of ["first", "second"]) query.elements[side + "_length"].disabled =
    blocked || !setup(side).kind;
  const saveButton = sheet.querySelector("button.primary");
  if (saveButton) saveButton.disabled = blocked;
  return blocked;
}

const player = new Measurements();
const envelope = new Envelope(readChoice, notify);
const overlay = new Overlay(readChoice, notify);
const archive = new SheetArchive(result => {
  visibleRequest = null;
  player.load(result);
  sheet.hidden = true;
  show("result");
  notify("正在查看档案里记录的原图和测量。");
}, notify);

async function sources(announce) {
  try {
    sourceChoices = await get("/sources");
    for (const side of ["first", "second"]) customize(side);
    if (announce) notify("已从原馆藏重新读取清单。");
  } catch (error) {
    notify(error.message, true);
  }
}

async function compare(event) {
  event.preventDefault();
  let input;
  try {
    input = readChoice();
  } catch (error) {
    notify(error.message, true);
    return;
  }
  const sequence = ++previewSeq;
  const button = event.submitter;
  button.disabled = true;
  try {
    const result = await send("/preview", input);
    if (sequence === previewSeq) {
      lastPreview = result;
      player.load(result);
      visibleRequest = input;
      const held = reflectOrientationGuard();
      sheet.hidden = false;
      if (!sheet.elements.title.value) sheet.elements.title.value = result.first.title + " · 测量";
      show("result");
      notify(held ?
        "实际叶基未确认：仅显示几何预览，已禁用实尺录入与正式测量单。" :
        "已按实际原图测出截面、轮廓和分区。");
    }
  } catch (error) {
    if (sequence === previewSeq) notify(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function save(event) {
  event.preventDefault();
  if (!visibleRequest || saving) return;
  if (reflectOrientationGuard()) {
    notify("实际叶基尚未确认，不能保存正式测量表。", true);
    return;
  }
  saving = true;
  const submit = event.submitter;
  submit.disabled = true;
  try {
    const result = await send("/sheets", {
      ...visibleRequest, title: sheet.elements.title.value, purpose: sheet.elements.purpose.value,
    });
    await archive.load(false);
    archive.set(result);
    notify("测量单已保存，可以在档案里重新打开。");
    show("sheets");
  } catch (error) {
    notify(error.message, true);
  } finally {
    saving = false;
    submit.disabled = false;
  }
}

for (const side of ["first", "second"]) {
  query.elements[side + "_kind"].addEventListener("change", () => customize(side));
}
query.addEventListener("change", () => {
  lastPreview = null;
  id("orientation-warning").hidden = true;
  envelope.update(Boolean(setup("second").kind));
  overlay.clear();
});
query.addEventListener("submit", compare);
sheet.addEventListener("submit", save);
id("reload-sources").addEventListener("click", () => sources(true));
for (const button of tabs) button.addEventListener("click", () => show(button.dataset.view));
show("result");
sources(false);
envelope.update(false);
archive.load(false);

