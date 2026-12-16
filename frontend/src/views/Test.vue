<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { api } from "../api";
import Marked from "./Marked.vue";

const props = defineProps({
  name: { type: String, default: "" },
});
const emit = defineEmits(["pick"]);

const scripts = ref([]);
const keyword = ref("");
const query = ref("");
const kind = ref("unmarked");
const items = ref([{ id: 1, text: "", patient_name: "", patient_info: "" }]);
const results = ref([]);
const error = ref("");
const busy = ref(false);
const hasName = ref(false);
const hasPatientInfo = ref(false);
const nameVar = "{{name}}";
const infoVar = "{{patient_info}}";
let nextId = 2;

function tokenText(value) {
  return Number.isInteger(value) ? `${value} token` : "没有返回";
}

function resultOf(index) {
  const found = results.value.find((item) => item.index === index + 1);
  if (!found) return { reply: "", ended: "", cost: "", hasResult: false };
  const seconds = Number(found.seconds);
  const reply = found.text || "";
  return {
    reply: found.error ? (reply ? `${reply}\n${found.error}` : found.error) : reply,
    ended: found.ok ? (found.finished ? "是" : "否") : "未能判断",
    cost: Number.isFinite(seconds) ? `${seconds.toFixed(1)} 秒` : "",
    hasResult: true,
    promptTokens: found.prompt_tokens,
    replyTokens: found.completion_tokens,
    cachedTokens: found.cached_tokens,
  };
}

async function importFile(item, event) {
  const file = event.target.files && event.target.files[0];
  event.target.value = "";
  if (!file) return;
  error.value = "";
  try {
    const text = await file.text();
    const parsed = await api("/api/parse", { method: "POST", body: { text } });
    item.text = parsed.history_text || "";
    const parsedName = (parsed.patient_name || "").trim();
    if (hasName.value && parsedName) {
      item.patient_name = parsedName;
    }
  } catch (err) {
    error.value = err.message;
  }
}

async function loadScriptFlags() {
  if (!props.name) {
    hasName.value = false;
    hasPatientInfo.value = false;
    return;
  }
  const script = await api(`/api/scripts/${encodeURIComponent(props.name)}`);
  hasName.value = Boolean(script.has_name);
  hasPatientInfo.value = Boolean(script.has_patient_info);
}

function addItem() {
  if (items.value.length >= 5) return;
  items.value.push({ id: nextId, text: "", patient_name: "", patient_info: "" });
  nextId += 1;
}

function removeItem(id) {
  items.value = items.value.filter((item) => item.id !== id);
}

async function run() {
  error.value = "";
  results.value = [];
  busy.value = true;
  try {
    const data = await api(`/api/scripts/${encodeURIComponent(props.name)}/unmarked`, {
      method: "POST",
      body: {
        items: items.value.map((item) => ({
          text: item.text,
          patient_name: hasName.value ? (item.patient_name || "").trim() : "",
          patient_info: hasPatientInfo.value ? (item.patient_info || "").trim() : "",
        })),
      },
    });
    results.value = data.results || [];
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

const shown = computed(() => {
  const text = query.value.trim().toLowerCase();
  if (!text) return scripts.value;
  return scripts.value.filter((item) => item.name.toLowerCase().includes(text));
});

async function load() {
  scripts.value = await api("/api/scripts");
}

function search() {
  query.value = keyword.value.trim();
}

watch(
  () => props.name,
  () => {
    loadScriptFlags().catch((err) => {
      error.value = err.message;
    });
  },
  { immediate: true },
);

onMounted(load);
</script>

<template>
  <section v-if="name" class="card">
    <div class="page-actions">
      <div class="toolbar" style="margin: 0">
        <button @click="emit('pick', '')">换一条</button>
      </div>
      <p class="muted" style="margin: 0">当前话术：{{ name }}</p>
    </div>
    <div class="choice">
      <label><input v-model="kind" type="radio" value="unmarked" />未标记数据</label>
      <label><input v-model="kind" type="radio" value="marked" />标记数据</label>
    </div>
    <template v-if="kind === 'unmarked'">
      <div class="tip-box">贴上已经发生的对话，或导入原来的 txt。一次最多 5 段。只有话术里写了 {{ nameVar }} / {{ infoVar }} 时才出现对应输入框；导入时若能认出姓名会自动填上。右边是回复、是否结束、耗时，都不能改。</div>
      <div v-for="(item, index) in items" :key="item.id" class="sample">
        <header>
          <strong>第 {{ index + 1 }} 段</strong>
          <span class="toolbar">
            <label class="as-button">
              导入
              <input class="file" type="file" accept=".txt,text/plain" @change="importFile(item, $event)" />
            </label>
            <button v-if="items.length > 1" :disabled="busy" @click="removeItem(item.id)">去掉</button>
          </span>
        </header>
        <div v-if="hasName || hasPatientInfo" class="pair" style="margin-bottom: 8px">
          <label v-if="hasName">
            患者姓名（可选）
            <input v-model="item.patient_name" :placeholder="`对应 ${nameVar}，例如：张三`" />
          </label>
          <label v-if="hasPatientInfo">
            患者信息（可选）
            <input v-model="item.patient_info" :placeholder="`对应 ${infoVar}，例如：骨科术后第 7 天`" />
          </label>
        </div>
        <div class="pair">
          <label>
            对话
            <textarea
              v-model="item.text"
              placeholder="一行一轮，例如：&#10;AI：您好，我是随访&#10;患者：方便"
            />
          </label>
          <div class="result-stack">
            <label class="reply">
              回复内容
              <textarea readonly :value="resultOf(index).reply" />
            </label>
            <label>
              对话结束
              <input readonly :value="resultOf(index).ended" />
            </label>
            <label>
              耗时
              <input readonly :value="resultOf(index).cost" />
            </label>
            <div v-if="resultOf(index).hasResult" class="lengths">
              <label>系统指令和本次请求 {{ tokenText(resultOf(index).promptTokens) }}</label>
              <label>回复 {{ tokenText(resultOf(index).replyTokens) }}</label>
              <label>缓存命中 {{ tokenText(resultOf(index).cachedTokens) }}</label>
            </div>
          </div>
        </div>
      </div>
      <div class="toolbar">
        <button :disabled="busy || items.length >= 5" @click="addItem">再加一段</button>
        <button class="primary" :disabled="busy" @click="run">{{ busy ? "正在测试…" : "测试" }}</button>
      </div>
      <p v-if="items.length >= 5" class="muted">已经有 5 段，不能再加。</p>
      <p v-if="error" class="error">{{ error }}</p>
    </template>
    <Marked v-else :name="name" />
  </section>

  <section v-else class="card">
    <div class="toolbar">
      <input v-model="keyword" placeholder="搜索名称" @keydown.enter="search" />
      <button class="primary" @click="search">查询</button>
    </div>
    <div class="tip-box">进来会先列出全部话术。想筛名字再输入后点查询；点名称进入测试。</div>
    <div v-if="!scripts.length" class="empty-state">还没有话术。请先在「话术管理」里新建。</div>
    <div v-else-if="!shown.length" class="empty-state">没有找到名称里包含「{{ query }}」的话术。</div>
    <div v-else class="table-wrap">
      <table class="plain">
        <thead>
          <tr>
            <th>名称</th>
            <th>注册或更新时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in shown" :key="item.id || item.name">
            <td>
              <button class="link" @click="emit('pick', item.name)">{{ item.name }}</button>
            </td>
            <td>{{ item.updated_at }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
