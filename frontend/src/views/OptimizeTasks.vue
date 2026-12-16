<script setup>
/** 话术优化菜单：先看全部优化任务，再新建或点进详情。 */
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { api } from "../api";

const props = defineProps({
  /** 从话术名单点「优化」时带上，新建时预填这套话术 */
  name: { type: String, default: "" },
  /** 为 true 时直接打开新建 */
  startCreate: { type: Boolean, default: false },
});
const emit = defineEmits(["back"]);

const statuses = ["未测试", "测试未通过", "测试通过", "建议必测", "已归档"];
/** 后端角色值 → 页面目录名 */
const ROLE_MUST = "每次必测";
const ROLE_FAIL = "只测失败";
const BUCKETS = [
  {
    role: ROLE_MUST,
    title: "必测数据",
    tip: "每一轮都会测，用来防止改坏原来已经对的地方。",
  },
  {
    role: ROLE_FAIL,
    title: "失败补测",
    tip: "第 1 轮会测；之后只有仍失败的才再测。",
  },
];
const mode = ref("list");
const scripts = ref([]);
const scriptName = ref("");
const tasks = ref([]);
const samples = ref([]);
/** @type {import('vue').Ref<Record<number, string>>} */
const selectedRoles = ref({});
/** 当前正在往哪个目录里选 */
const pickBucket = ref(ROLE_MUST);
const draftBucketIds = ref([]);
const form = ref({ task_name: "", description: "", max_rounds: 3, guidance_text: "" });
const current = ref(null);
const pickOpen = ref(false);
const expanded = ref({});
const detail = ref(null);
const resultDetail = ref(null);
const roundTab = ref(0);
const saveExperience = ref(false);
/** @type {import('vue').Ref<Array<{ text: string, to_script: boolean, to_global: boolean }>>} */
const directionRows = ref([]);
const depositMessage = ref("");
const guidanceBusy = ref(false);
const depositBusy = ref(false);
const sedimentGlobal = ref([]);
const sedimentScript = ref([]);
const sedimentOpen = ref({ global: false, script: false });
const sedimentBusy = ref(false);
const error = ref("");
const pickError = ref("");
const busy = ref(false);
let timer = 0;

function mergeCacheKey(name) {
  return `opt_merge_guidance:${name || ""}`;
}

function readMergeCache(name) {
  if (!name || typeof localStorage === "undefined") return "";
  try {
    return String(localStorage.getItem(mergeCacheKey(name)) || "");
  } catch {
    return "";
  }
}

function writeMergeCache(name, text) {
  if (!name || typeof localStorage === "undefined") return;
  try {
    const value = String(text || "").trim();
    if (value) localStorage.setItem(mergeCacheKey(name), value);
    else localStorage.removeItem(mergeCacheKey(name));
  } catch {
    /* ignore */
  }
}

function sedimentLines(items) {
  return (items || [])
    .map((item) => String(item?.text || "").trim())
    .filter(Boolean);
}

function roleLabel(role) {
  if (role === ROLE_MUST) return "必测数据";
  if (role === ROLE_FAIL) return "失败补测";
  return role || "—";
}

function bucketMeta(role) {
  return BUCKETS.find((item) => item.role === role) || BUCKETS[0];
}

function activeScript() {
  return (
    (current.value && current.value.script_name) ||
    scriptName.value ||
    props.name ||
    ""
  );
}

const folders = computed(() => {
  const map = new Map();
  for (const sample of samples.value) {
    if (!map.has(sample.folder_name)) {
      map.set(sample.folder_name, {
        name: sample.folder_name,
        counts: { 未测试: 0, 测试未通过: 0, 测试通过: 0, 建议必测: 0, 已归档: 0 },
        byStatus: { 未测试: [], 测试未通过: [], 测试通过: [], 建议必测: [], 已归档: [] },
      });
    }
    const folder = map.get(sample.folder_name);
    const status = statuses.includes(sample.item_status) ? sample.item_status : "未测试";
    folder.byStatus[status].push(sample);
    folder.counts[status] += 1;
  }
  return [...map.values()];
});

const selectedSamples = computed(() =>
  samples.value
    .filter((item) => selectedRoles.value[item.id])
    .map((item) => ({ ...item, role: selectedRoles.value[item.id] })),
);

const mustSamples = computed(() =>
  selectedSamples.value.filter((item) => item.role === ROLE_MUST),
);

const failSamples = computed(() =>
  selectedSamples.value.filter((item) => item.role === ROLE_FAIL),
);

const otherBucketRole = computed(() =>
  pickBucket.value === ROLE_MUST ? ROLE_FAIL : ROLE_MUST,
);

const otherBucketIds = computed(() =>
  Object.entries(selectedRoles.value)
    .filter(([, role]) => role === otherBucketRole.value)
    .map(([id]) => Number(id)),
);

const changed = computed(
  () =>
    current.value &&
    (current.value.final_prompt || "") !== (current.value.original_prompt || ""),
);

const running = computed(
  () =>
    tasks.value.some((task) =>
      ["排队中", "测试中", "评价中", "改写中"].includes(task.status),
    ) ||
    (current.value &&
      ["排队中", "测试中", "评价中", "改写中"].includes(current.value.status)),
);

function progressText(task) {
  if (task.status === "排队中") return "还没开始";
  if (task.status === "测试中") return "正在测试样例（先测正确率）";
  if (task.status === "评价中") return "正在评价";
  if (task.status === "改写中") return `正在改第 ${Number(task.optimize_count || 0) + 1} 次话术`;
  if (task.status === "已完成") {
    const tip = task.stop_reason || "完成";
    return `${tip}，改了 ${task.optimize_count || 0} 次`;
  }
  return task.error || "已中断";
}

function statusBadgeClass(status) {
  if (status === "已完成") return "badge ok";
  if (status === "已中断") return "badge danger";
  if (["测试中", "评价中", "改写中", "排队中"].includes(status)) return "badge info live";
  return "badge muted";
}

function sampleBadgeClass(status, passed) {
  if (passed === true || status === "测试通过") return "badge ok";
  if (passed === false || status === "测试未通过" || status === "测试失败") return "badge danger";
  if (status === "测试中" || status === "评价中") return "badge info live";
  return "badge muted";
}

function accuracyParts(task) {
  const rows = task?.samples || [];
  if (!rows.length) return { text: "—", passed: 0, total: 0, pct: null };
  const tested = rows.filter((item) => item.latest_passed !== null && item.latest_passed !== undefined);
  if (!tested.length) return { text: "尚未测出", passed: 0, total: rows.length, pct: null };
  const passed = tested.filter((item) => item.latest_passed).length;
  const pct = Math.round((passed * 100) / tested.length);
  return { text: `${passed}/${tested.length}（${pct}%）`, passed, total: tested.length, pct };
}

function accuracyText(task) {
  return accuracyParts(task).text;
}

function baselineNote(task) {
  const notes = task?.notes || [];
  const found = notes.find((item) => String(item).startsWith("基线正确率："));
  return found || "";
}

function processSteps(task) {
  if (task?.trace?.length) return task.trace;
  const notes = task?.notes || [];
  return notes.map((text) => ({ kind: "说明", text, at: "" }));
}

function timelineKindClass(kind) {
  const key = String(kind || "步骤").replace(/\s+/g, "");
  return `kind-${key}`;
}

function backToList() {
  mode.value = "list";
  current.value = null;
  depositMessage.value = "";
  loadTasks().catch((err) => {
    error.value = err.message;
  });
}

function secondsText(value) {
  const number = Number(value);
  return Number.isFinite(number) ? `${number.toFixed(1)} 秒` : "—";
}

function takenByOther(id) {
  return otherBucketIds.value.includes(id);
}

function statusChecked(folderName, statusName) {
  const ids = samples.value
    .filter((item) => item.folder_name === folderName && item.item_status === statusName)
    .map((item) => item.id)
    .filter((id) => !takenByOther(id));
  return ids.length > 0 && ids.every((id) => draftBucketIds.value.includes(id));
}

function toggleExpand(folderName) {
  expanded.value = { ...expanded.value, [folderName]: !expanded.value[folderName] };
}

function totalSelectedCount(extraIds = draftBucketIds.value) {
  const other = otherBucketIds.value;
  const set = new Set([...other, ...extraIds]);
  return set.size;
}

function toggleSample(id) {
  pickError.value = "";
  if (takenByOther(id)) {
    pickError.value = `这条已在「${roleLabel(otherBucketRole.value)}」里，不能再放进这边。`;
    return;
  }
  if (draftBucketIds.value.includes(id)) {
    draftBucketIds.value = draftBucketIds.value.filter((item) => item !== id);
    return;
  }
  if (totalSelectedCount([...draftBucketIds.value, id]) > 50) {
    pickError.value = "两个目录加起来最多 50 条样例";
    return;
  }
  draftBucketIds.value = [...draftBucketIds.value, id];
}

function toggleStatus(folderName, statusName) {
  pickError.value = "";
  const ids = samples.value
    .filter((item) => item.folder_name === folderName && item.item_status === statusName)
    .map((item) => item.id)
    .filter((id) => !takenByOther(id));
  if (!ids.length) return;
  if (statusChecked(folderName, statusName)) {
    draftBucketIds.value = draftBucketIds.value.filter((id) => !ids.includes(id));
    return;
  }
  const next = [...draftBucketIds.value];
  for (const id of ids) {
    if (next.includes(id)) continue;
    if (totalSelectedCount([...next, id]) > 50) {
      pickError.value = "两个目录加起来最多 50 条样例";
      break;
    }
    next.push(id);
  }
  draftBucketIds.value = next;
}

function removeSelected(id) {
  const next = { ...selectedRoles.value };
  delete next[id];
  selectedRoles.value = next;
}

async function loadScripts() {
  scripts.value = await api("/api/scripts");
  if (!scriptName.value) {
    scriptName.value = props.name || scripts.value[0]?.name || "";
  }
}

async function loadTasks() {
  const data = await api("/api/optimize-tasks");
  tasks.value = data.tasks || [];
}

function isJunkDirection(text) {
  const value = String(text || "").trim();
  if (!value) return true;
  if (value.startsWith("决策") || value.includes("决策:") || value.includes("决策：")) return true;
  if (value.startsWith("基线正确率")) return true;
  if (/正确率\s*\d+\s*\/\s*\d+/.test(value) && value.length < 48) return true;
  return false;
}

function directionRowsFromTask(task) {
  // 只认任务结束时模型归纳的通用方向；没有就空着，不要用执行日志凑数。
  const list = Array.isArray(task?.directions) ? task.directions : [];
  return list
    .map((text) => String(text || "").trim())
    .filter((text) => !isJunkDirection(text))
    .map((text) => ({
      text,
      to_script: false,
      to_global: false,
    }));
}

function syncDirectionRows(task) {
  directionRows.value = directionRowsFromTask(task);
  depositMessage.value = "";
}

async function loadSediment(name = scriptName.value) {
  sedimentGlobal.value = [];
  sedimentScript.value = [];
  if (!name) return;
  sedimentBusy.value = true;
  try {
    const data = await api(`/api/scripts/${encodeURIComponent(name)}/sediment`);
    sedimentGlobal.value = data.global || [];
    sedimentScript.value = data.script || [];
  } catch (err) {
    error.value = err.message;
  } finally {
    sedimentBusy.value = false;
  }
}

async function openCreate() {
  error.value = "";
  form.value = { task_name: "", description: "", max_rounds: 3, guidance_text: "" };
  selectedRoles.value = {};
  samples.value = [];
  detail.value = null;
  pickOpen.value = false;
  current.value = null;
  directionRows.value = [];
  depositMessage.value = "";
  sedimentOpen.value = { global: false, script: false };
  try {
    await loadScripts();
    if (!scriptName.value) {
      scriptName.value = props.name || scripts.value[0]?.name || "";
    }
    form.value.guidance_text = readMergeCache(scriptName.value);
    mode.value = "create";
    await loadSediment(scriptName.value);
  } catch (err) {
    error.value = err.message;
  }
}

async function onScriptChange() {
  selectedRoles.value = {};
  samples.value = [];
  sedimentOpen.value = { global: false, script: false };
  form.value.guidance_text = readMergeCache(scriptName.value);
  error.value = "";
  await loadSediment(scriptName.value);
}

async function generateMergedGuidance() {
  error.value = "";
  if (!scriptName.value) {
    error.value = "请先选择要优化的话术";
    return;
  }
  if (!sedimentLines(sedimentGlobal.value).length && !sedimentLines(sedimentScript.value).length) {
    error.value = "还没有沉淀可合并。完成一次优化后，可把修改方向勾进沉淀。";
    return;
  }
  guidanceBusy.value = true;
  try {
    const data = await api(
      `/api/scripts/${encodeURIComponent(scriptName.value)}/sediment/merge`,
      { method: "POST", body: {} },
    );
    form.value.guidance_text = data.guidance || "";
    writeMergeCache(scriptName.value, form.value.guidance_text);
    if (data.sediment) {
      sedimentGlobal.value = data.sediment.global || [];
      sedimentScript.value = data.sediment.script || [];
    }
    if (!form.value.guidance_text) {
      error.value = "合并后没有得到可用内容，可以稍后再试或自己填写。";
    }
  } catch (err) {
    error.value = err.message;
  } finally {
    guidanceBusy.value = false;
  }
}

function onMergedGuidanceInput() {
  writeMergeCache(scriptName.value, form.value.guidance_text);
}

function addDirectionRow() {
  directionRows.value = [
    ...directionRows.value,
    { text: "", to_script: false, to_global: false },
  ];
}

function removeDirectionRow(index) {
  directionRows.value = directionRows.value.filter((_, i) => i !== index);
}

async function saveDirectionEdits() {
  if (!current.value) return;
  const name = activeScript();
  error.value = "";
  depositBusy.value = true;
  try {
    current.value = await api(
      `/api/scripts/${encodeURIComponent(name)}/optimize-tasks/${current.value.id}/directions`,
      {
        method: "POST",
        body: { directions: directionRows.value.map((row) => row.text) },
      },
    );
    if (!current.value.script_name) current.value.script_name = name;
    syncDirectionRows(current.value);
    depositMessage.value = "修改方向已保存。";
  } catch (err) {
    error.value = err.message;
  } finally {
    depositBusy.value = false;
  }
}

async function depositSelected() {
  if (!current.value) return;
  const name = activeScript();
  const items = directionRows.value
    .filter((row) => (row.text || "").trim() && (row.to_script || row.to_global))
    .map((row) => ({
      text: row.text.trim(),
      to_script: !!row.to_script,
      to_global: !!row.to_global,
    }));
  if (!items.length) {
    error.value = "请先填写方向，并至少勾选「本话术沉淀」或「全部话术沉淀」中的一项。";
    return;
  }
  error.value = "";
  depositBusy.value = true;
  try {
    const result = await api(
      `/api/scripts/${encodeURIComponent(name)}/optimize-tasks/${current.value.id}/deposit`,
      {
        method: "POST",
        body: {
          items,
          directions: directionRows.value.map((row) => row.text),
        },
      },
    );
    current.value = result.task || current.value;
    if (!current.value.script_name) current.value.script_name = name;
    syncDirectionRows(current.value);
    depositMessage.value = `已写入 ${result.added || 0} 条沉淀。勾选已清空，可继续编辑。`;
  } catch (err) {
    error.value = err.message;
  } finally {
    depositBusy.value = false;
  }
}

async function openPicker(role) {
  error.value = "";
  pickError.value = "";
  if (!scriptName.value) {
    error.value = "请先选择要优化的话术";
    return;
  }
  pickBucket.value = role;
  try {
    samples.value = await api(`/api/scripts/${encodeURIComponent(scriptName.value)}/marked-samples`);
    draftBucketIds.value = Object.entries(selectedRoles.value)
      .filter(([, itemRole]) => itemRole === role)
      .map(([id]) => Number(id));
    const first = samples.value[0];
    expanded.value = first ? { [first.folder_name]: true } : {};
    pickOpen.value = true;
  } catch (err) {
    error.value = err.message;
  }
}

function confirmPick() {
  pickError.value = "";
  const role = pickBucket.value;
  const rebuilt = {};
  for (const [id, itemRole] of Object.entries(selectedRoles.value)) {
    if (itemRole !== role) rebuilt[Number(id)] = itemRole;
  }
  for (const id of draftBucketIds.value) {
    if (rebuilt[id] && rebuilt[id] !== role) {
      pickError.value = `「${samples.value.find((item) => item.id === id)?.sample_name || id}」已在另一目录，不能重复选择。`;
      return;
    }
    rebuilt[id] = role;
  }
  if (Object.keys(rebuilt).length > 50) {
    pickError.value = "两个目录加起来最多 50 条样例";
    return;
  }
  selectedRoles.value = rebuilt;
  pickOpen.value = false;
}

function closePick() {
  pickOpen.value = false;
  pickError.value = "";
  draftBucketIds.value = [];
}

async function startTask() {
  error.value = "";
  if (!scriptName.value) {
    error.value = "请先选择要优化的话术";
    return;
  }
  if (!form.value.task_name.trim()) {
    error.value = "请填写优化名称";
    return;
  }
  const picked = Object.entries(selectedRoles.value);
  if (!mustSamples.value.length && !failSamples.value.length) {
    error.value = "「必测数据」和「失败补测」不能同时为空，请至少选一边。";
    return;
  }
  for (const [, role] of picked) {
    if (role !== ROLE_MUST && role !== ROLE_FAIL) {
      error.value = "样例目录不对，请重新选择数据";
      return;
    }
  }
  const maxRounds = Number(form.value.max_rounds);
  if (!Number.isFinite(maxRounds) || maxRounds < 1 || maxRounds > 10) {
    error.value = "最多优化次数请填 1 到 10";
    return;
  }
  busy.value = true;
  try {
    current.value = await api(`/api/scripts/${encodeURIComponent(scriptName.value)}/optimize-tasks`, {
      method: "POST",
      body: {
        task_name: form.value.task_name,
        description: form.value.description,
        max_rounds: maxRounds,
        guidance_text: form.value.guidance_text || "",
        samples: picked.map(([label_id, role]) => ({
          label_id: Number(label_id),
          role,
        })),
      },
    });
    if (!current.value.script_name) current.value.script_name = scriptName.value;
    saveExperience.value = !!current.value.save_experience;
    syncDirectionRows(current.value);
    roundTab.value = 0;
    mode.value = "detail";
    await loadTasks();
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function openTask(task) {
  error.value = "";
  resultDetail.value = null;
  const name = task.script_name || scriptName.value || props.name;
  if (!name) {
    error.value = "找不到这条任务属于哪套话术";
    return;
  }
  try {
    current.value = await api(
      `/api/scripts/${encodeURIComponent(name)}/optimize-tasks/${task.id}`,
    );
    if (!current.value.script_name) current.value.script_name = name;
    scriptName.value = name;
    saveExperience.value = !!current.value.save_experience;
    syncDirectionRows(current.value);
    const rounds = current.value.rounds || [];
    roundTab.value = rounds.length ? rounds.length - 1 : 0;
    mode.value = "detail";
  } catch (err) {
    error.value = err.message;
  }
}

async function applyPrompt() {
  if (!current.value) return;
  const name = activeScript();
  if (!window.confirm("确定用这次优化后的话术指令替换当前话术吗？旧话术会留在历史里。")) {
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    current.value = await api(
      `/api/scripts/${encodeURIComponent(name)}/optimize-tasks/${current.value.id}/apply`,
      {
        method: "POST",
        body: { save_experience: saveExperience.value },
      },
    );
    if (!current.value.script_name) current.value.script_name = name;
    await loadTasks();
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function toggleExperience() {
  if (!current.value || current.value.status !== "已完成") return;
  const name = activeScript();
  error.value = "";
  try {
    current.value = await api(
      `/api/scripts/${encodeURIComponent(name)}/optimize-tasks/${current.value.id}/experience`,
      {
        method: "POST",
        body: { save_experience: saveExperience.value },
      },
    );
    if (!current.value.script_name) current.value.script_name = name;
  } catch (err) {
    error.value = err.message;
    saveExperience.value = !!current.value?.save_experience;
  }
}

async function refresh() {
  try {
    await loadTasks();
    if (mode.value === "detail" && current.value) {
      const name = activeScript();
      const previousStatus = current.value.status;
      current.value = await api(
        `/api/scripts/${encodeURIComponent(name)}/optimize-tasks/${current.value.id}`,
      );
      if (!current.value.script_name) current.value.script_name = name;
      saveExperience.value = !!current.value.save_experience;
      if (current.value.status === "已完成" && previousStatus !== "已完成") {
        syncDirectionRows(current.value);
      }
      const rounds = current.value.rounds || [];
      if (rounds.length && roundTab.value > rounds.length - 1) {
        roundTab.value = rounds.length - 1;
      }
    }
  } catch (err) {
    error.value = err.message;
  }
}

const currentRound = computed(() => {
  const rounds = current.value?.rounds || [];
  return rounds[roundTab.value] || null;
});

watch(
  () => props.name,
  (value) => {
    if (value) scriptName.value = value;
  },
);

onMounted(async () => {
  try {
    await loadScripts();
    await loadTasks();
    if (props.startCreate) await openCreate();
  } catch (err) {
    error.value = err.message;
  }
  timer = window.setInterval(() => {
    if (running.value) refresh();
  }, 2000);
});

onUnmounted(() => {
  window.clearInterval(timer);
});
</script>

<template>
  <div class="page-actions">
    <div class="toolbar" style="margin: 0">
      <button v-if="mode === 'list'" class="primary" @click="openCreate">新建优化任务</button>
      <button v-else type="button" @click="backToList">返回任务列表</button>
      <button v-if="mode === 'detail' && current" type="button" :disabled="busy" @click="refresh">刷新进度</button>
    </div>
    <p v-if="mode === 'list'" class="muted" style="margin: 0">先建任务，再点「查看」看过程和结果。</p>
  </div>

  <template v-if="mode === 'create'">
    <h2>新建优化任务</h2>
    <div class="tip-box">
      先选话术 → 可选带入沉淀方向 → 分别选「必测数据」和「失败补测」。同一条不能进两边；两边不能同时为空；合计最多 50 条。
    </div>
    <div class="form-grid">
      <label>
        要优化的话术
        <select v-model="scriptName" @change="onScriptChange">
          <option value="">请选择</option>
          <option v-for="item in scripts" :key="item.name" :value="item.name">{{ item.name }}</option>
        </select>
      </label>
      <label>
        最多优化次数
        <input v-model.number="form.max_rounds" type="number" min="1" max="10" />
      </label>
      <label class="full">
        优化名称
        <input v-model="form.task_name" placeholder="例如：心血管第一批优化" />
      </label>
      <label class="full">
        说明（可空）
        <textarea v-model="form.description" placeholder="写给自己看的备注" rows="2" style="min-height: 72px" />
      </label>
    </div>

    <section class="sediment-panel">
      <h3>沉淀优化方向</h3>
      <p class="muted">先看已有沉淀（只读），需要时再生成合并结果，给这次改写当参考。没有沉淀可跳过。</p>

      <div class="sediment-block">
        <button
          type="button"
          class="sediment-toggle"
          :disabled="!scriptName || sedimentBusy"
          @click="sedimentOpen.global = !sedimentOpen.global"
        >
          <span>{{ sedimentOpen.global ? "▼" : "▶" }}</span>
          <strong>已有全部话术沉淀内容</strong>
          <span class="muted">{{ sedimentLines(sedimentGlobal).length }} 条 · 只读</span>
        </button>
        <div v-if="sedimentOpen.global" class="sediment-body">
          <p v-if="sedimentBusy" class="muted">正在加载…</p>
          <p v-else-if="!sedimentLines(sedimentGlobal).length" class="muted">还没有全部话术沉淀。</p>
          <ol v-else class="sediment-list">
            <li v-for="(line, index) in sedimentLines(sedimentGlobal)" :key="`g-${index}`">{{ line }}</li>
          </ol>
        </div>
      </div>

      <div class="sediment-block">
        <button
          type="button"
          class="sediment-toggle"
          :disabled="!scriptName || sedimentBusy"
          @click="sedimentOpen.script = !sedimentOpen.script"
        >
          <span>{{ sedimentOpen.script ? "▼" : "▶" }}</span>
          <strong>当前话术沉淀内容</strong>
          <span class="muted">{{ sedimentLines(sedimentScript).length }} 条 · 只读</span>
        </button>
        <div v-if="sedimentOpen.script" class="sediment-body">
          <p v-if="sedimentBusy" class="muted">正在加载…</p>
          <p v-else-if="!sedimentLines(sedimentScript).length" class="muted">当前话术还没有沉淀。</p>
          <ol v-else class="sediment-list">
            <li v-for="(line, index) in sedimentLines(sedimentScript)" :key="`s-${index}`">{{ line }}</li>
          </ol>
        </div>
      </div>

      <div class="sediment-block merged">
        <div class="sediment-merged-head">
          <strong>合并后的沉淀内容</strong>
          <button
            type="button"
            class="primary"
            :disabled="!scriptName || guidanceBusy || sedimentBusy"
            @click="generateMergedGuidance"
          >
            {{ guidanceBusy ? "正在生成…" : "生成" }}
          </button>
        </div>
        <p class="muted">根据「全部话术沉淀」和「当前话术沉淀」合并生成，可再改字。以前合并过的会自动带出来。</p>
        <textarea
          v-model="form.guidance_text"
          rows="5"
          style="min-height: 120px"
          placeholder="点「生成」合并两边沉淀；也可自己填写。没有沉淀时可留空。"
          @input="onMergedGuidanceInput"
        />
      </div>
    </section>

    <div class="bucket-grid">
      <section v-for="bucket in BUCKETS" :key="bucket.role" class="bucket-card">
        <header class="bucket-head">
          <div>
            <h3>{{ bucket.title }}</h3>
            <p class="muted">{{ bucket.tip }}</p>
          </div>
          <button type="button" class="primary" :disabled="!scriptName" @click="openPicker(bucket.role)">
            选择{{ bucket.title }}
          </button>
        </header>
        <p class="bucket-count">
          已选 {{ bucket.role === ROLE_MUST ? mustSamples.length : failSamples.length }} 条
        </p>
        <p
          v-if="!(bucket.role === ROLE_MUST ? mustSamples.length : failSamples.length)"
          class="muted"
        >
          还没有选样例。
        </p>
        <div v-else class="table-wrap">
          <table class="plain">
            <thead>
              <tr>
                <th>文件夹</th>
                <th>样例</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in bucket.role === ROLE_MUST ? mustSamples : failSamples"
                :key="item.id"
              >
                <td>{{ item.folder_name }}</td>
                <td>{{ item.sample_name }}</td>
                <td><button type="button" class="danger" @click="removeSelected(item.id)">去掉</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
    <p class="muted">合计已选 {{ selectedSamples.length }} / 50</p>

    <div class="toolbar">
      <button class="primary" :disabled="busy" @click="startTask">
        {{ busy ? "正在开始…" : "开始优化" }}
      </button>
      <button type="button" :disabled="busy" @click="backToList">取消</button>
    </div>
  </template>

  <template v-else-if="mode === 'detail' && current">
    <div class="page-actions" style="margin-top: 4px">
      <div>
        <h2 style="margin: 0">{{ current.task_name || "优化任务" }}</h2>
        <p class="muted" style="margin: 4px 0 0">
          话术：{{ current.script_name || activeScript() }}
          <span v-if="current.description"> · {{ current.description }}</span>
        </p>
      </div>
      <span :class="statusBadgeClass(current.status)">{{ current.status }}</span>
    </div>

    <div class="summary-grid">
      <div class="summary-card">
        <p class="label">当前进度</p>
        <p class="value" style="font-size: 15px">{{ progressText(current) }}</p>
      </div>
      <div class="summary-card">
        <p class="label">正确率</p>
        <p class="value">{{ accuracyText(current) }}</p>
      </div>
      <div class="summary-card">
        <p class="label">已改写</p>
        <p class="value">{{ current.optimize_count || 0 }} / {{ current.max_rounds }}</p>
      </div>
      <div class="summary-card">
        <p class="label">样例数</p>
        <p class="value">{{ current.total || (current.samples || []).length }}</p>
      </div>
    </div>

    <div class="status-chip-row">
      <span class="tag">开始于 {{ current.created_at }}</span>
      <span v-if="baselineNote(current)" class="badge info">{{ baselineNote(current) }}</span>
      <span v-if="current.guidance_text" class="badge muted">已带入沉淀方向</span>
      <span v-if="current.applied" class="badge ok">已更新到话术</span>
    </div>
    <p v-if="current.error" class="error">{{ current.error }}</p>

    <div class="section-head">
      <h3>执行过程</h3>
      <p class="muted" style="margin: 0">从开始到结束的每一步，方便回看卡在哪。</p>
    </div>
    <div v-if="processSteps(current).length" class="timeline">
      <article
        v-for="(step, index) in processSteps(current)"
        :key="index"
        class="timeline-item"
        :class="timelineKindClass(step.kind)"
      >
        <div class="timeline-top">
          <span class="tag">{{ step.kind || "步骤" }}</span>
          <span class="timeline-meta">第 {{ index + 1 }} 步</span>
          <span v-if="step.at" class="timeline-meta">{{ step.at }}</span>
        </div>
        <p class="timeline-text">{{ step.text || step }}</p>
      </article>
    </div>
    <div v-else class="empty-state">还没有执行记录，任务刚开始或尚未写入过程。</div>

    <div class="section-head">
      <h3>参与样例</h3>
      <p class="muted" style="margin: 0">最近一轮的结果；点「查看」看回复和原因。</p>
    </div>
    <div class="table-wrap">
      <table class="plain">
        <thead>
          <tr>
            <th>文件夹</th>
            <th>样例</th>
            <th>类型</th>
            <th>最近结果</th>
            <th>原因</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in current.samples || []" :key="item.id">
            <td>{{ item.folder_name }}</td>
            <td>{{ item.sample_name }}</td>
            <td><span class="tag">{{ roleLabel(item.role) }}</span></td>
            <td>
              <span :class="sampleBadgeClass(item.latest_status, item.latest_passed)">
                {{ item.latest_status || "等待" }}
              </span>
            </td>
            <td class="clip" :title="item.latest_reason">{{ item.latest_reason || "—" }}</td>
            <td><button type="button" @click="resultDetail = item">查看</button></td>
          </tr>
        </tbody>
      </table>
    </div>

    <template v-if="(current.rounds || []).length">
      <div class="section-head">
        <h3>各轮测试</h3>
        <p class="muted" style="margin: 0">每一轮用的是哪一版话术，结果如何。</p>
      </div>
      <div class="tabs">
        <button
          v-for="(round, index) in current.rounds"
          :key="round.id"
          type="button"
          :class="{ active: roundTab === index }"
          @click="roundTab = index"
        >
          第 {{ round.round_index + 1 }} 轮
          <span class="muted"> · 改了 {{ round.optimize_count_after }} 次</span>
        </button>
      </div>
      <div v-if="currentRound">
        <p class="muted">
          本轮用的是改了 {{ currentRound.optimize_count_after }} 次后的话术 · {{ currentRound.created_at }}
        </p>
        <div class="table-wrap">
          <table class="plain">
            <thead>
              <tr>
                <th>样例</th>
                <th>类型</th>
                <th>结果</th>
                <th>回复</th>
                <th>原因</th>
                <th>耗时</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in currentRound.results || []" :key="`${currentRound.id}-${item.sample_id}`">
                <td>{{ item.sample_name }}</td>
                <td>{{ roleLabel(item.role) }}</td>
                <td>
                  <span :class="sampleBadgeClass(item.status, item.passed)">{{ item.status }}</span>
                </td>
                <td class="clip" :title="item.reply_text">{{ item.reply_text || "—" }}</td>
                <td class="clip" :title="item.reason">{{ item.reason || "—" }}</td>
                <td>{{ secondsText(item.seconds) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <template v-if="current.status === '已完成'">
      <h3>优化结果</h3>
      <p>{{ current.stop_reason }}。改了 {{ current.optimize_count }} 次。</p>
      <div class="detail-block">
        <h4>修改方向</h4>
        <p class="muted">
          优化结束后由模型根据多轮测试与改写归纳的通用结论，不特指某一通对话。可改字；没有结论时可以为空。勾选后写入沉淀，默认都不勾。
        </p>
        <p v-if="!directionRows.length" class="muted">这次没有归纳出可沉淀的方向，可点「加一条」自己写，也可以先空着。</p>
        <div v-for="(row, index) in directionRows" :key="index" class="direction-row">
          <div class="toolbar" style="align-items: flex-start">
            <strong style="min-width: 28px; padding-top: 8px">{{ index + 1 }}.</strong>
            <textarea v-model="row.text" rows="2" style="flex: 1" />
            <button type="button" class="danger" @click="removeDirectionRow(index)">去掉</button>
          </div>
          <div class="toolbar">
            <label class="check-line">
              <input class="tick" type="checkbox" v-model="row.to_script" />
              加入本次话术沉淀
            </label>
            <label class="check-line">
              <input class="tick" type="checkbox" v-model="row.to_global" />
              加入所有话术沉淀
            </label>
          </div>
        </div>
        <div class="toolbar">
          <button type="button" @click="addDirectionRow">加一条</button>
          <button type="button" :disabled="depositBusy" @click="saveDirectionEdits">
            {{ depositBusy ? "正在保存…" : "保存方向文字" }}
          </button>
          <button type="button" class="primary" :disabled="depositBusy" @click="depositSelected">
            {{ depositBusy ? "正在写入…" : "写入勾选的沉淀" }}
          </button>
        </div>
        <p v-if="depositMessage" class="ok">{{ depositMessage }}</p>
      </div>
      <div v-if="changed">
        <div
          v-for="(change, index) in current.changes || []"
          :key="index"
          :class="change.op === 'delete' ? 'diff-del diff-line' : 'diff-add diff-line'"
        >
          <template v-if="change.op === 'delete'">删掉：{{ change.old }}</template>
          <template v-else-if="change.op === 'insert'">加上：{{ change.new }}</template>
          <template v-else>把「{{ change.old }}」改成「{{ change.new }}」</template>
        </div>
        <label>
          新话术指令
          <textarea :value="current.final_prompt" readonly />
        </label>
      </div>
      <p v-else class="muted">话术没有变化，不用替换。</p>
      <div v-if="current.experience" class="detail-block">
        <h4>这次优化经验</h4>
        <div class="detail-text">{{ current.experience }}</div>
        <label class="check-line">
          <input class="tick" type="checkbox" v-model="saveExperience" @change="toggleExperience" />
          保存为经验（以后可沉淀到历史经验）
        </label>
      </div>
      <div class="toolbar" v-if="changed && !current.applied">
        <button class="primary" :disabled="busy" @click="applyPrompt">
          {{ busy ? "正在更新…" : "确认更新话术指令" }}
        </button>
      </div>
      <p v-if="current.applied" class="ok">已经换成新话术。旧的留在历史里。</p>
    </template>
  </template>

  <template v-else>
    <div class="tip-box">
      这里看全部优化任务。点「新建优化任务」开始；点「查看」看时间线、样例结果，并确认是否更新话术。
    </div>
    <div v-if="!tasks.length" class="empty-state">
      还没有优化任务。点右上角「新建优化任务」开始第一次。
    </div>
    <div v-else class="table-wrap">
      <table class="plain">
        <thead>
          <tr>
            <th>话术</th>
            <th>名称</th>
            <th>说明</th>
            <th>开始时间</th>
            <th>状态</th>
            <th>进度</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="task in tasks" :key="task.id">
            <td>{{ task.script_name || "—" }}</td>
            <td>{{ task.task_name || "—" }}</td>
            <td class="clip" :title="task.description">{{ task.description || "—" }}</td>
            <td>{{ task.created_at }}</td>
            <td><span :class="statusBadgeClass(task.status)">{{ task.status }}</span></td>
            <td class="clip" :title="progressText(task)">{{ progressText(task) }}</td>
            <td><button class="primary" @click="openTask(task)">查看</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
  <p v-if="error" class="error">{{ error }}</p>

  <div v-if="pickOpen" class="mask" @click.self="closePick">
    <div class="dialog pick">
      <h3>选择{{ bucketMeta(pickBucket).title }}</h3>
      <p class="muted">{{ bucketMeta(pickBucket).tip }}</p>
      <p class="muted">
        已在另一目录「{{ roleLabel(otherBucketRole) }}」里的样例不能再选。
        本目录已勾 {{ draftBucketIds.length }} 条；两目录合计 {{ totalSelectedCount() }} / 50。
      </p>
      <p v-if="!folders.length" class="muted">还没有标记样例。</p>
      <section v-for="folder in folders" :key="folder.name" class="folder-pick">
        <button type="button" class="folder-toggle" @click="toggleExpand(folder.name)">
          <span>{{ expanded[folder.name] ? "▼" : "▶" }}</span>
          <strong>{{ folder.name }}</strong>
          <span class="muted">
            未测试 {{ folder.counts["未测试"] }} · 测试未通过 {{ folder.counts["测试未通过"] }} · 测试通过 {{ folder.counts["测试通过"] }} · 建议必测 {{ folder.counts["建议必测"] }} · 已归档 {{ folder.counts["已归档"] }}
          </span>
        </button>
        <div v-if="expanded[folder.name]" class="folder-body">
          <div v-for="statusName in statuses" :key="statusName" class="status-block">
            <label class="check-line">
              <input
                class="tick"
                type="checkbox"
                :checked="statusChecked(folder.name, statusName)"
                :disabled="!folder.byStatus[statusName].some((item) => !takenByOther(item.id))"
                @change="toggleStatus(folder.name, statusName)"
              />
              <strong>{{ statusName }} {{ folder.counts[statusName] }}</strong>
            </label>
            <p v-if="!folder.byStatus[statusName].length" class="muted">没有样例</p>
            <div v-else class="table-wrap">
              <table class="plain">
                <thead>
                  <tr>
                    <th></th>
                    <th>序号</th>
                    <th>名称</th>
                    <th>对话内容</th>
                    <th>正确回复</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="item in folder.byStatus[statusName]"
                    :key="item.id"
                    :class="{ muted: takenByOther(item.id) }"
                  >
                    <td>
                      <input
                        class="tick"
                        type="checkbox"
                        :checked="draftBucketIds.includes(item.id)"
                        :disabled="takenByOther(item.id) || (totalSelectedCount() >= 50 && !draftBucketIds.includes(item.id))"
                        @change="toggleSample(item.id)"
                      />
                    </td>
                    <td>{{ item.item_name }}</td>
                    <td>
                      {{ item.sample_name }}
                      <span v-if="takenByOther(item.id)" class="tag">已在{{ roleLabel(otherBucketRole) }}</span>
                    </td>
                    <td class="clip" :title="item.dialogue">{{ item.dialogue || "—" }}</td>
                    <td class="clip" :title="item.expected_text">{{ item.expected_text }}</td>
                    <td><button type="button" @click="detail = item">查看详情</button></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </section>
      <p v-if="pickError" class="error">{{ pickError }}</p>
      <div class="toolbar">
        <button class="primary" @click="confirmPick">确定放入{{ bucketMeta(pickBucket).title }}</button>
        <button @click="closePick">取消</button>
      </div>
    </div>
  </div>

  <div v-if="detail" class="mask upper" @click.self="detail = null">
    <div class="dialog wide">
      <h3>样例 {{ detail.sample_name }}</h3>
      <p class="muted">{{ detail.folder_name }} · 序号 {{ detail.item_name }} · {{ detail.item_status }}</p>
      <div class="detail-block">
        <h4>对话内容</h4>
        <div class="detail-text">{{ detail.dialogue || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>现有回复</h4>
        <div class="detail-text">{{ detail.current_text || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>正确回复</h4>
        <div class="detail-text">{{ detail.expected_text || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>备注</h4>
        <div class="detail-text">{{ detail.note || "—" }}</div>
      </div>
      <div class="toolbar">
        <button @click="detail = null">关闭</button>
      </div>
    </div>
  </div>

  <div v-if="resultDetail" class="mask upper" @click.self="resultDetail = null">
    <div class="dialog wide">
      <h3>样例 {{ resultDetail.sample_name }}</h3>
      <p class="muted">
        {{ resultDetail.folder_name }} · {{ roleLabel(resultDetail.role) }} · {{ resultDetail.latest_status }}
      </p>
      <div class="detail-block">
        <h4>最近测试回复</h4>
        <div class="detail-text">{{ resultDetail.latest_reply || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>评价原因</h4>
        <div class="detail-text">{{ resultDetail.latest_reason || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>对话内容</h4>
        <div class="detail-text">{{ resultDetail.dialogue || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>正确回复</h4>
        <div class="detail-text">{{ resultDetail.expected_text || "—" }}</div>
      </div>
      <div class="toolbar">
        <button @click="resultDetail = null">关闭</button>
      </div>
    </div>
  </div>
</template>
