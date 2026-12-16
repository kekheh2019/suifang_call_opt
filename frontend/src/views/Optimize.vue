<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { api, stream } from "../api";

const scripts = ref([]);
const scriptName = ref("");
const script = ref(null);
const collections = ref([]);
const collection = ref("");
const newCollection = ref("");
const tab = ref("未测试");
const samples = ref([]);
const checked = ref([]);
const maxRounds = ref(3);
const error = ref("");
const status = ref("");
const busy = ref(false);
const run = ref(null);
const rules = ref([]);

const examples = ref([]);
const rawText = ref("");
const parsed = ref(null);
const marks = ref({});
const background = ref("");
const trialInput = ref("");
const trialTurns = ref([]);

const tabs = [
  { id: "未测试", label: "未测试" },
  { id: "未测试通过", label: "未测试通过" },
  { id: "测试通过", label: "测试通过" },
  { id: "每次必测", label: "每次必测" },
];

const promptDraft = ref("");

async function loadScripts() {
  scripts.value = await api("/api/scripts");
  const meta = await api("/api/meta");
  rules.value = meta.rules;
  examples.value = await api("/api/examples");
  if (!scriptName.value && scripts.value.length) {
    scriptName.value = scripts.value[0].name;
  }
}

async function loadScript() {
  if (!scriptName.value) {
    script.value = null;
    collections.value = [];
    return;
  }
  script.value = await api(`/api/scripts/${encodeURIComponent(scriptName.value)}`);
  promptDraft.value = script.value.script_prompt;
  collections.value = await api(`/api/scripts/${encodeURIComponent(scriptName.value)}/collections`);
  if (!collections.value.find((item) => item.name === collection.value)) {
    collection.value = collections.value[0]?.name || "";
  }
  run.value = collection.value
    ? await api(`/api/scripts/${encodeURIComponent(scriptName.value)}/collections/${encodeURIComponent(collection.value)}/last-run`)
    : null;
  await loadSamples();
}

async function loadSamples() {
  samples.value = [];
  checked.value = [];
  if (!scriptName.value || !collection.value) return;
  const must = tab.value === "每次必测";
  const query = must ? "?must_only=true" : `?status=${encodeURIComponent(tab.value)}`;
  samples.value = await api(
    `/api/scripts/${encodeURIComponent(scriptName.value)}/collections/${encodeURIComponent(collection.value)}/samples${query}`,
  );
}

watch(scriptName, loadScript);
watch([collection, tab], loadSamples);

async function savePrompt() {
  error.value = "";
  script.value = await api(`/api/scripts/${encodeURIComponent(scriptName.value)}`, {
    method: "PUT",
    body: { script_prompt: promptDraft.value },
  });
  status.value = "话术 prompt 已保存。";
}

async function addCollection() {
  error.value = "";
  try {
    await api(`/api/scripts/${encodeURIComponent(scriptName.value)}/collections`, {
      method: "POST",
      body: { name: newCollection.value },
    });
    collection.value = newCollection.value.trim();
    newCollection.value = "";
    await loadScript();
  } catch (err) {
    error.value = err.message;
  }
}

async function removeCollection() {
  if (!collection.value) return;
  if (!window.confirm(`删除集合「${collection.value}」？里面的样例会一起删除。`)) return;
  await api(
    `/api/scripts/${encodeURIComponent(scriptName.value)}/collections/${encodeURIComponent(collection.value)}`,
    { method: "DELETE" },
  );
  collection.value = "";
  await loadScript();
}

function toggle(name) {
  checked.value = checked.value.includes(name)
    ? checked.value.filter((item) => item !== name)
    : [...checked.value, name];
}

async function loadExample(name) {
  const data = await api(`/api/examples/${encodeURIComponent(name)}`);
  rawText.value = data.text;
  await parseRaw();
}

async function parseRaw() {
  error.value = "";
  try {
    parsed.value = await api("/api/parse", { method: "POST", body: { text: rawText.value } });
    marks.value = {};
    parsed.value.turns.forEach((turn, index) => {
      if (turn.role === "ai") {
        marks.value[index] = {
          name: `第${index + 1}句`,
          expected_text: "",
          expected_finished: false,
          rules: [],
          note: "",
          must_test: false,
        };
      }
    });
  } catch (err) {
    error.value = err.message;
  }
}

function historyBefore(index) {
  return (parsed.value?.turns || [])
    .slice(0, index)
    .map((turn) => `${turn.role === "ai" ? "AI" : "患者"}：${turn.text}`)
    .join("\n");
}

async function saveMark(index) {
  if (!collection.value) {
    error.value = "请先选择或新建一个集合。";
    return;
  }
  const mark = marks.value[index];
  const turn = parsed.value.turns[index];
  error.value = "";
  try {
    await api(
      `/api/scripts/${encodeURIComponent(scriptName.value)}/collections/${encodeURIComponent(collection.value)}/samples`,
      {
        method: "POST",
        body: {
          name: mark.name,
          history_text: historyBefore(index),
          original_text: turn.text,
          expected_text: mark.expected_text,
          expected_finished: mark.expected_finished,
          rules: mark.rules,
          note: mark.note,
          must_test: mark.must_test,
          call_id: parsed.value.meta?.call_id || "",
          background: background.value,
          status: "未测试",
        },
      },
    );
    tab.value = "未测试";
    await loadSamples();
    status.value = `已保存样例「${mark.name}」到未测试。`;
  } catch (err) {
    error.value = err.message;
  }
}

async function sendTrial() {
  if (!trialInput.value.trim()) return;
  trialTurns.value.push({ role: "patient", text: trialInput.value.trim() });
  trialInput.value = "";
  error.value = "";
  busy.value = true;
  try {
    const reply = await api("/api/chat", {
      method: "POST",
      body: { script_name: scriptName.value, turns: trialTurns.value, background: background.value },
    });
    if (!reply.ok) {
      error.value = reply.error || "这一轮没有按规定格式回答";
      return;
    }
    trialTurns.value.push({ role: "ai", text: reply.text, finished: reply.finished });
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

function saveTrialTurn(index) {
  rawText.value = trialTurns.value
    .slice(0, index + 1)
    .map((turn) => `${turn.role === "ai" ? "AI" : "患者"}：${turn.text}`)
    .join("\n");
  parseRaw();
}

async function runAction(kind) {
  if (!checked.value.length) {
    error.value = "请先勾选至少一条测试样例。";
    return;
  }
  error.value = "";
  busy.value = true;
  status.value = "";
  const path = `/api/scripts/${encodeURIComponent(scriptName.value)}/collections/${encodeURIComponent(collection.value)}/${kind}`;
  try {
    if (kind === "optimize") {
      await stream(path, { names: checked.value, max_rounds: maxRounds.value }, (event) => {
        if (event.type === "status") status.value = event.text;
        if (event.type === "error") error.value = event.text;
        if (event.type === "done") {
          run.value = event.run;
          status.value = event.run.stop_reason;
        }
      });
    } else {
      const data = await api(path, { method: "POST", body: { names: checked.value } });
      status.value = `测完 ${data.results.length} 条。`;
    }
    await loadSamples();
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function applyRun() {
  if (!run.value?.final_prompt) return;
  await api(`/api/scripts/${encodeURIComponent(scriptName.value)}/apply`, {
    method: "POST",
    body: { script_prompt: run.value.final_prompt, note: "换成优化后的话术" },
  });
  await loadScript();
  status.value = "已换成新话术。旧的留在注册页的历史里。";
}

async function removeSample(name) {
  if (!window.confirm(`删除样例「${name}」？`)) return;
  await api(
    `/api/scripts/${encodeURIComponent(scriptName.value)}/collections/${encodeURIComponent(collection.value)}/samples/${encodeURIComponent(name)}`,
    { method: "DELETE" },
  );
  await loadSamples();
}

const changed = computed(() => run.value && run.value.final_prompt !== run.value.original_prompt);

onMounted(loadScripts);
</script>

<template>
  <section class="card" v-if="!scripts.length">
    <p>还没有话术。请先到「话术模板注册」新建一套。</p>
  </section>
  <template v-else>
    <section class="card">
      <div class="row">
        <label class="grow">当前话术
          <select v-model="scriptName">
            <option v-for="item in scripts" :key="item.name" :value="item.name">{{ item.name }}</option>
          </select>
        </label>
        <label class="grow">这次操作的集合
          <select v-model="collection">
            <option value="">请选择</option>
            <option v-for="item in collections" :key="item.name" :value="item.name">{{ item.name }}</option>
          </select>
        </label>
      </div>
      <div class="toolbar">
        <input v-model="newCollection" placeholder="新集合名称" style="max-width: 220px" />
        <button @click="addCollection">新建集合</button>
        <button class="danger" :disabled="!collection" @click="removeCollection">删除集合</button>
      </div>
      <label>话术 prompt（只改这一段）
        <textarea v-model="promptDraft" />
      </label>
      <button class="primary" @click="savePrompt">保存话术 prompt</button>
    </section>

    <section class="card" v-if="collection">
      <div class="tabs">
        <button v-for="item in tabs" :key="item.id" :class="{ active: tab === item.id }" @click="tab = item.id">
          {{ item.label }}
        </button>
      </div>
      <div class="toolbar">
        <label>最多优化次数 <input v-model.number="maxRounds" type="number" min="1" max="10" style="width: 80px" /></label>
        <button :disabled="busy" @click="runAction('test')">测试勾选</button>
        <button class="primary" :disabled="busy" @click="runAction('optimize')">自动优化</button>
        <button :disabled="busy" @click="runAction('remark')">根据话术重新标记</button>
      </div>
      <p v-if="status" class="ok">{{ status }}</p>
      <p v-if="error" class="error">{{ error }}</p>
      <p v-if="!samples.length" class="muted">这个文件夹里还没有样例。</p>
      <article v-for="item in samples" :key="item.name" class="sample">
        <header>
          <label><input type="checkbox" :checked="checked.includes(item.name)" @change="toggle(item.name)" /> {{ item.name }}</label>
          <span>
            <span class="tag">{{ item.status }}</span>
            <span v-if="item.must_test" class="tag">每次必测</span>
            <button class="danger" @click="removeSample(item.name)">删除</button>
          </span>
        </header>
        <p class="muted">当时这句：{{ item.original_text || "（无）" }}</p>
        <p class="muted">正确说法：{{ item.expected_text || "（没写，只看规则和 finished）" }} / finished：{{ item.expected_finished ? "结束" : "未结束" }}</p>
        <p v-if="item.last_result">最近结果：{{ item.last_result.passed ? "通过" : "未通过" }}。模型说：{{ item.last_result.reply_text }}。{{ item.last_result.reason }}</p>
      </article>
    </section>

    <section class="card" v-if="run && run.final_prompt">
      <h2>最近一次优化</h2>
      <p>{{ run.stop_reason }}。改了 {{ run.optimize_count }} 次。</p>
      <p v-for="(note, index) in run.notes" :key="index">{{ note }}</p>
      <div v-if="changed">
        <div v-for="(change, index) in run.changes" :key="index" :class="change.op === 'delete' ? 'diff-del diff-line' : 'diff-add diff-line'">
          <template v-if="change.op === 'delete'">删掉：{{ change.old }}</template>
          <template v-else-if="change.op === 'insert'">加上：{{ change.new }}</template>
          <template v-else>把「{{ change.old }}」改成「{{ change.new }}」</template>
        </div>
        <label>新话术 prompt<textarea :value="run.final_prompt" readonly /></label>
        <button class="primary" @click="applyRun">换成这条</button>
      </div>
      <p v-else class="muted">话术没有变化，不用替换。</p>
    </section>

    <section class="card">
      <h2>从对话打标</h2>
      <p class="muted">chat_samples 里的文件只是例子。解析后，在 AI 的某一句上保存，一处就是当前集合里的一条样例。</p>
      <label>患者背景（可选）<input v-model="background" /></label>
      <div class="toolbar">
        <button v-for="name in examples" :key="name" @click="loadExample(name)">{{ name }}</button>
      </div>
      <textarea v-model="rawText" placeholder="把通话原文贴在这里" />
      <button @click="parseRaw">解析成对话</button>
      <div v-if="parsed">
        <article v-for="(turn, index) in parsed.turns" :key="index" class="turn">
          <strong>{{ turn.role === "ai" ? "AI" : "患者" }}</strong> {{ turn.text }}
          <div v-if="turn.role === 'ai' && marks[index]" class="mark">
            <label>样例名称<input v-model="marks[index].name" /></label>
            <label>正确的 text<textarea v-model="marks[index].expected_text" /></label>
            <label><input type="checkbox" v-model="marks[index].expected_finished" /> 这轮应该结束（finished = true，默认不勾）</label>
            <label><input type="checkbox" v-model="marks[index].must_test" /> 每次必测</label>
            <div>
              <label v-for="rule in rules" :key="rule" style="display: block">
                <input type="checkbox" :value="rule" v-model="marks[index].rules" /> {{ rule }}
              </label>
            </div>
            <label>补充说明<input v-model="marks[index].note" /></label>
            <button class="primary" @click="saveMark(index)">保存这一条到当前集合</button>
          </div>
        </article>
      </div>
    </section>

    <section class="card">
      <h2>试聊</h2>
      <div v-for="(turn, index) in trialTurns" :key="index" class="turn">
        <strong>{{ turn.role === "ai" ? "AI" : "患者" }}</strong>
        {{ turn.text }}
        <span v-if="turn.role === 'ai'" class="tag">{{ turn.finished ? "结束" : "未结束" }}</span>
        <button v-if="turn.role === 'ai'" @click="saveTrialTurn(index)">拿到上面去打标</button>
      </div>
      <div class="toolbar">
        <input v-model="trialInput" placeholder="你扮演患者说的话" @keyup.enter="sendTrial" />
        <button :disabled="busy" @click="sendTrial">发送</button>
      </div>
    </section>
  </template>
</template>
