<script setup>
/** 新建标记：序号自动编号。对话可手写后格式化，或导入。打标只在 AI 一侧。 */
import { computed, onMounted, reactive, ref, watch } from "vue";
import { api } from "../api";

const props = defineProps({
  scriptName: { type: String, required: true },
  folder: { type: String, required: true },
});
const emit = defineEmits(["back", "done"]);

const serial = ref(0);
const draft = ref("");
const turns = ref([]);
const marks = reactive({});
const patientName = ref("");
const patientInfo = ref("");
const hasName = ref(false);
const hasPatientInfo = ref(false);
const error = ref("");
const busy = ref(false);
const saving = ref(false);
const nameVar = "{{name}}";
const infoVar = "{{patient_info}}";

const blocks = computed(() => {
  const list = [];
  let index = 0;
  const rows = turns.value;
  if (rows[0] && rows[0].role === "ai") {
    list.push({ kind: "alone", ai: 0 });
    index = 1;
  }
  while (index < rows.length) {
    const turn = rows[index];
    if (turn.role === "patient") {
      const block = { kind: "pair", patient: index, ai: null };
      index += 1;
      if (rows[index] && rows[index].role === "ai") {
        block.ai = index;
        index += 1;
      }
      list.push(block);
      continue;
    }
    list.push({ kind: "alone", ai: index });
    index += 1;
  }
  return list;
});

function draftFromTurns() {
  return turns.value
    .map((turn) => `${turn.role === "ai" ? "AI" : "患者"}：${turn.text}`)
    .join("\n");
}

watch(
  turns,
  () => {
    draft.value = draftFromTurns();
    turns.value.forEach((turn, index) => {
      const mark = marks[index];
      if (mark && mark.synced && turn.role === "ai") mark.current_text = turn.text || "";
    });
  },
  { deep: true },
);

function resetMarks() {
  for (const key of Object.keys(marks)) delete marks[key];
}

function canMarkPatient(blockIndex) {
  const block = blocks.value[blockIndex];
  if (!block || block.patient == null || block.ai !== null) return false;
  return blockIndex === blocks.value.length - 1;
}

function toggleMark(index) {
  if (!marks[index]) {
    const turn = turns.value[index];
    const fromAi = Boolean(turn && turn.role === "ai");
    marks[index] = {
      open: true,
      current_text: fromAi ? turn.text || "" : "",
      expected_text: "",
      note: "",
      finished: false,
      synced: fromAi,
      missing: false,
    };
    return;
  }
  if (marks[index].open && !(marks[index].expected_text || "").trim()) {
    marks[index].missing = true;
    error.value = "已标记的要填写正确回复";
    return;
  }
  marks[index].missing = false;
  marks[index].open = !marks[index].open;
  if (error.value === "已标记的要填写正确回复") error.value = "";
}

function cancelMark(index) {
  delete marks[index];
}

function markLabel(index) {
  const mark = marks[index];
  if (!mark) return "标记";
  if (mark.open) return "收起";
  return "已标记";
}

function applyParsed(parsed) {
  turns.value = (parsed.turns || []).map((turn) => ({ role: turn.role, text: turn.text || "" }));
  resetMarks();
  const parsedName = (parsed.patient_name || "").trim();
  if (hasName.value && parsedName) {
    patientName.value = parsedName;
  }
}

async function loadScriptFlags() {
  const script = await api(`/api/scripts/${encodeURIComponent(props.scriptName)}`);
  hasName.value = Boolean(script.has_name);
  hasPatientInfo.value = Boolean(script.has_patient_info);
  if (!hasName.value) patientName.value = "";
  if (!hasPatientInfo.value) patientInfo.value = "";
}

async function formatDraft() {
  error.value = "";
  if (!draft.value.trim()) {
    error.value = "请先写下对话，或导入 txt。";
    return;
  }
  busy.value = true;
  try {
    const parsed = await api("/api/parse", { method: "POST", body: { text: draft.value } });
    applyParsed(parsed);
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function importFile(event) {
  const file = event.target.files && event.target.files[0];
  event.target.value = "";
  if (!file) return;
  error.value = "";
  busy.value = true;
  try {
    const text = await file.text();
    const parsed = await api("/api/parse", { method: "POST", body: { text } });
    applyParsed(parsed);
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function loadSerial() {
  const data = await api(
    `/api/scripts/${encodeURIComponent(props.scriptName)}/marked-folders/${encodeURIComponent(props.folder)}/items?status=未测试`,
  );
  serial.value = data.next_number || 1;
}

async function save() {
  error.value = "";
  const kept = [];
  const indexMap = {};
  turns.value.forEach((turn, index) => {
    const text = (turn.text || "").trim();
    if (!text) return;
    indexMap[index] = kept.length;
    kept.push({ role: turn.role, text });
  });
  const keptMarks = Object.entries(marks);
  if (!keptMarks.length) {
    error.value = "请至少标记一处";
    return;
  }
  if (keptMarks.some(([index]) => indexMap[index] === undefined)) {
    error.value = "有标记的那一句被删空了";
    return;
  }
  if (keptMarks.some(([, mark]) => !(mark.expected_text || "").trim())) {
    keptMarks.forEach(([, mark]) => {
      if (!(mark.expected_text || "").trim()) {
        mark.open = true;
        mark.missing = true;
      }
    });
    error.value = "已标记的要填写正确回复";
    return;
  }
  const payloadMarks = keptMarks.map(([index, mark]) => ({
    turn_index: indexMap[index],
    current_text: (mark.current_text || "").trim(),
    expected_text: mark.expected_text.trim(),
    note: (mark.note || "").trim(),
    finished: Boolean(mark.finished),
  }));
  busy.value = true;
  saving.value = true;
  try {
    await api(
      `/api/scripts/${encodeURIComponent(props.scriptName)}/marked-folders/${encodeURIComponent(props.folder)}/items`,
      {
        method: "POST",
        body: {
          name: String(serial.value),
          turns: kept,
          marks: payloadMarks,
          patient_name: hasName.value ? patientName.value.trim() : "",
          patient_info: hasPatientInfo.value ? patientInfo.value.trim() : "",
        },
      },
    );
    emit("done");
  } catch (err) {
    error.value = err.message;
    if (err.message === "这个名称已经有了") loadSerial().catch(() => {});
  } finally {
    saving.value = false;
    busy.value = false;
  }
}

onMounted(() => {
  Promise.all([loadSerial(), loadScriptFlags()]).catch((err) => {
    error.value = err.message;
  });
});
</script>

<template>
  <div class="toolbar">
    <button @click="emit('back')">返回</button>
  </div>
  <h2>新建标记数据</h2>
  <p>文件夹：{{ folder }}</p>
  <p>序号：{{ serial || "…" }}</p>
  <p class="muted">可以在下面写对话，再点格式化。也可以导入 txt。开头如果是 AI，这一句单独放，后面是患者一句、AI 一句。句子都能改。一个标记点是一条测试样例。点「标记」展开，点「取消标记」就去掉。对话最后停在患者这边时，也可以标，这时现有 AI 回复先空着。只有话术指令里写了 {{ nameVar }} / {{ infoVar }} 时，才会出现对应输入框；导入时若能认出姓名会自动填上。</p>
  <div v-if="hasName || hasPatientInfo" class="pair" style="margin-bottom: 12px">
    <label v-if="hasName">
      患者姓名（可选）
      <input v-model="patientName" :placeholder="`对应 ${nameVar}，例如：张三`" />
    </label>
    <label v-if="hasPatientInfo">
      患者信息（可选）
      <input v-model="patientInfo" :placeholder="`对应 ${infoVar}，例如：骨科术后第 7 天`" />
    </label>
  </div>
  <label>
    对话
    <textarea
      v-model="draft"
      class="draft-box"
      placeholder="一行一轮，例如：&#10;AI：您好，我是随访&#10;患者：方便&#10;AI：伤口还疼吗"
    />
  </label>
  <div class="toolbar">
    <button type="button" :disabled="busy" @click="formatDraft">格式化</button>
    <label class="as-button">
      导入
      <input class="file" type="file" accept=".txt,text/plain" @change="importFile" />
    </label>
  </div>
  <p v-if="!turns.length" class="muted">格式化或导入之后，句子会成对出现在下面。</p>
  <div v-for="(block, blockIndex) in blocks" :key="blockIndex" class="talk-block">
    <div v-if="block.patient != null" class="talk-line patient">
      <span class="who">患者</span>
      <textarea v-model="turns[block.patient].text" rows="1" />
      <button
        v-if="canMarkPatient(blockIndex)"
        type="button"
        class="mark-toggle"
        :class="{ on: marks[block.patient] }"
        @click="toggleMark(block.patient)"
      >
        {{ markLabel(block.patient) }}
      </button>
    </div>
    <div v-if="canMarkPatient(blockIndex) && marks[block.patient] && marks[block.patient].open" class="mark">
      <label>
        现有AI回复
        <textarea v-model="marks[block.patient].current_text" placeholder="对话停在患者这里，还没有 AI 回复" />
      </label>
      <label>
        正确回复
        <textarea v-model="marks[block.patient].expected_text" placeholder="这句应该怎么说，必填" @input="marks[block.patient].missing = false" />
        <span v-if="marks[block.patient].missing" class="field-error">已标记的要填写正确回复</span>
      </label>
      <label>
        备注
        <textarea v-model="marks[block.patient].note" placeholder="想补充的说明，可以不填" />
      </label>
      <div class="mark-actions">
        <button type="button" class="danger" @click="cancelMark(block.patient)">取消标记</button>
      </div>
    </div>
    <template v-if="block.ai !== null">
      <div class="talk-line ai">
        <span class="who">AI</span>
        <textarea v-model="turns[block.ai].text" rows="1" />
        <button
          type="button"
          class="mark-toggle"
          :class="{ on: marks[block.ai] }"
          @click="toggleMark(block.ai)"
        >
          {{ markLabel(block.ai) }}
        </button>
      </div>
      <div v-if="marks[block.ai] && marks[block.ai].open" class="mark">
        <label>
          现有AI回复
          <textarea
            v-model="marks[block.ai].current_text"
            placeholder="默认是这句 AI 说的话"
            @input="marks[block.ai].synced = false"
          />
        </label>
        <label>
          正确回复
          <textarea v-model="marks[block.ai].expected_text" placeholder="这句应该怎么说，必填" @input="marks[block.ai].missing = false" />
          <span v-if="marks[block.ai].missing" class="field-error">已标记的要填写正确回复</span>
        </label>
        <label>
          备注
          <textarea v-model="marks[block.ai].note" placeholder="想补充的说明，可以不填" />
        </label>
        <div class="mark-actions">
          <button type="button" class="danger" @click="cancelMark(block.ai)">取消标记</button>
        </div>
      </div>
    </template>
  </div>
  <div class="toolbar">
    <button class="primary" :disabled="busy" @click="save">{{ saving ? "正在保存…" : "保存" }}</button>
  </div>
  <p v-if="error" class="error">{{ error }}</p>
</template>
