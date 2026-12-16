<script setup>
/** 测试任务：先填序号、名称、说明，再弹窗勾选各文件夹里的样例。 */
import { computed, onMounted, onUnmounted, ref } from "vue";
import { api } from "../api";

const props = defineProps({
  name: { type: String, required: true },
});
const emit = defineEmits(["back"]);

const statuses = ["未测试", "测试未通过", "测试通过", "建议必测", "已归档"];
const originFilters = ["全部", "未测试", "测试未通过", "测试通过", "建议必测", "已归档"];
const mode = ref("list");
const tasks = ref([]);
const nextNumber = ref(1);
const samples = ref([]);
const selected = ref([]);
const draftSelected = ref([]);
const form = ref({ task_name: "", description: "" });
const current = ref(null);
const pickOpen = ref(false);
const expanded = ref({});
const detail = ref(null);
const resultDetail = ref(null);
const filterResult = ref("全部");
const filterOrigin = ref("全部");
const error = ref("");
const pickError = ref("");
const busy = ref(false);
let timer = 0;

const resultFilters = ["全部", "通过", "未通过", "测试失败", "未出结果"];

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
  samples.value.filter((item) => selected.value.includes(item.id)),
);

const filteredSamples = computed(() => {
  const rows = current.value?.samples || [];
  return rows.filter((item) => {
    if (filterOrigin.value !== "全部" && (item.origin_status || "未测试") !== filterOrigin.value) {
      return false;
    }
    if (filterResult.value === "全部") return true;
    if (filterResult.value === "未出结果") {
      return ["等待", "测试中", "待评价"].includes(item.status);
    }
    return item.status === filterResult.value;
  });
});

const running = computed(() =>
  tasks.value.some((task) => ["排队中", "测试中", "评价中"].includes(task.status))
  || (current.value && ["排队中", "测试中", "评价中"].includes(current.value.status)),
);

function progressText(task) {
  if (task.status === "排队中") return "还没开始";
  if (task.status === "测试中") return `正在测试 ${task.tested}/${task.total}`;
  if (task.status === "评价中") return `正在评价，已评 ${task.judged}/${task.total}`;
  if (task.status === "已完成") return `完成，通过 ${task.passed}，未通过 ${task.failed}`;
  return task.error || `停了，已测 ${task.tested}/${task.total}`;
}

function processText(sample) {
  if (sample.status === "等待") return "等待测试";
  if (sample.status === "测试中") return "正在测试";
  if (sample.status === "待评价") return "等待评价";
  if (sample.status === "通过" || sample.status === "未通过" || sample.status === "测试失败") return "已处理";
  return sample.status || "—";
}

function verdictLabel(sample) {
  if (sample.status === "等待" || sample.status === "测试中" || sample.status === "待评价") return "—";
  if (sample.status === "通过") return "通过";
  if (sample.status === "未通过") return "未通过";
  if (sample.status === "测试失败") return "测试失败";
  return "—";
}

function secondsText(value) {
  const number = Number(value);
  return Number.isFinite(number) ? `${number.toFixed(1)} 秒` : "—";
}

function statusChecked(folderName, statusName) {
  const ids = samples.value
    .filter((item) => item.folder_name === folderName && item.item_status === statusName)
    .map((item) => item.id);
  return ids.length > 0 && ids.every((id) => draftSelected.value.includes(id));
}

function toggleExpand(folderName) {
  expanded.value = { ...expanded.value, [folderName]: !expanded.value[folderName] };
}

function toggleSample(id) {
  pickError.value = "";
  if (draftSelected.value.includes(id)) {
    draftSelected.value = draftSelected.value.filter((item) => item !== id);
    return;
  }
  if (draftSelected.value.length >= 50) {
    pickError.value = "一次最多选择 50 条样例";
    return;
  }
  draftSelected.value = [...draftSelected.value, id];
}

function toggleStatus(folderName, statusName) {
  pickError.value = "";
  const ids = samples.value
    .filter((item) => item.folder_name === folderName && item.item_status === statusName)
    .map((item) => item.id);
  if (!ids.length) return;
  if (statusChecked(folderName, statusName)) {
    draftSelected.value = draftSelected.value.filter((id) => !ids.includes(id));
    return;
  }
  const next = [...draftSelected.value];
  for (const id of ids) {
    if (next.includes(id)) continue;
    if (next.length >= 50) {
      pickError.value = "一次最多选择 50 条样例";
      break;
    }
    next.push(id);
  }
  draftSelected.value = next;
}

async function loadTasks() {
  const data = await api(`/api/scripts/${encodeURIComponent(props.name)}/test-tasks`);
  tasks.value = data.tasks || [];
  nextNumber.value = data.next_number || 1;
}

async function openCreate() {
  error.value = "";
  form.value = { task_name: "", description: "" };
  selected.value = [];
  samples.value = [];
  detail.value = null;
  pickOpen.value = false;
  mode.value = "create";
  try {
    await loadTasks();
  } catch (err) {
    error.value = err.message;
  }
}

async function openPicker() {
  error.value = "";
  pickError.value = "";
  try {
    samples.value = await api(`/api/scripts/${encodeURIComponent(props.name)}/marked-samples`);
    draftSelected.value = [...selected.value];
    const first = samples.value[0];
    expanded.value = first ? { [first.folder_name]: true } : {};
    pickOpen.value = true;
  } catch (err) {
    error.value = err.message;
  }
}

function confirmPick() {
  selected.value = [...draftSelected.value];
  pickOpen.value = false;
  pickError.value = "";
}

function closePick() {
  pickOpen.value = false;
  pickError.value = "";
}

async function startTask() {
  error.value = "";
  if (!form.value.task_name.trim()) {
    error.value = "请填写测试名称";
    return;
  }
  if (!selected.value.length) {
    error.value = "请先选择数据";
    return;
  }
  busy.value = true;
  try {
    current.value = await api(`/api/scripts/${encodeURIComponent(props.name)}/test-tasks`, {
      method: "POST",
      body: {
        task_name: form.value.task_name,
        description: form.value.description,
        label_ids: selected.value,
      },
    });
    mode.value = "detail";
    await loadTasks();
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function openTask(id) {
  error.value = "";
  filterResult.value = "全部";
  filterOrigin.value = "全部";
  resultDetail.value = null;
  try {
    current.value = await api(`/api/scripts/${encodeURIComponent(props.name)}/test-tasks/${id}`);
    mode.value = "detail";
  } catch (err) {
    error.value = err.message;
  }
}

async function refresh() {
  try {
    await loadTasks();
    if (mode.value === "detail" && current.value) {
      current.value = await api(
        `/api/scripts/${encodeURIComponent(props.name)}/test-tasks/${current.value.id}`,
      );
    }
  } catch (err) {
    error.value = err.message;
  }
}

onMounted(async () => {
  try {
    await loadTasks();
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
  <div class="toolbar">
    <button @click="emit('back')">返回文件夹</button>
    <button v-if="mode === 'list'" class="primary" @click="openCreate">新建测试任务</button>
    <button v-else-if="mode === 'create'" @click="mode = 'list'">返回任务列表</button>
    <button v-else @click="mode = 'list'">返回任务列表</button>
  </div>

  <template v-if="mode === 'create'">
    <h2>新建测试任务</h2>
    <p class="muted">先写清这次测什么，再点「选择数据」勾选样例。一次最多 50 条。开始后后台自己测，这条记录会留下来。序号会自动排，不用填。</p>
    <label>
      测试名称
      <input v-model="form.task_name" placeholder="例如：第一批抽测" />
    </label>
    <label>
      说明
      <textarea v-model="form.description" placeholder="可以不填" />
    </label>
    <div class="toolbar">
      <button type="button" @click="openPicker">选择数据</button>
      <span class="muted">已选 {{ selected.length }} / 50</span>
    </div>
    <p v-if="selectedSamples.length" class="muted">已选样例：{{ selectedSamples.map((item) => `${item.folder_name}/${item.sample_name}`).join("、") }}</p>
    <div class="toolbar">
      <button class="primary" :disabled="busy" @click="startTask">
        {{ busy ? "正在开始…" : "开始测试" }}
      </button>
    </div>
  </template>

  <template v-else-if="mode === 'detail' && current">
    <h2>{{ current.task_name || "测试任务" }}</h2>
    <p>{{ current.created_at }} · {{ current.status }} · {{ progressText(current) }}</p>
    <p v-if="current.description" class="muted">说明：{{ current.description }}</p>
    <p class="muted">下面是这次重新测试的结果。标记里原来的内容在详情里也能看到。</p>
    <div class="toolbar filters">
      <label class="inline">
        本次评价
        <select v-model="filterResult">
          <option v-for="item in resultFilters" :key="item" :value="item">{{ item }}</option>
        </select>
      </label>
      <label class="inline">
        原有情况
        <select v-model="filterOrigin">
          <option v-for="item in originFilters" :key="item" :value="item">{{ item }}</option>
        </select>
      </label>
      <span class="muted">显示 {{ filteredSamples.length }} / {{ (current.samples || []).length }}</span>
    </div>
    <p v-if="!filteredSamples.length" class="muted">没有符合筛选条件的样例。</p>
    <div v-else class="table-wrap">
      <table class="plain">
        <thead>
          <tr>
            <th>文件夹</th>
            <th>样例</th>
            <th>处理情况</th>
            <th>本次测试回复</th>
            <th>本次评价</th>
            <th>评价原因</th>
            <th>耗时</th>
            <th>原有情况</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in filteredSamples" :key="item.id">
            <td>{{ item.folder_name }}</td>
            <td>{{ item.sample_name }}</td>
            <td>{{ processText(item) }}</td>
            <td class="clip" :title="item.reply_text">{{ item.reply_text || "—" }}</td>
            <td>{{ verdictLabel(item) }}</td>
            <td class="clip" :title="item.reason">{{ item.reason || "—" }}</td>
            <td>{{ secondsText(item.seconds) }}</td>
            <td>{{ item.origin_status || "未测试" }}</td>
            <td><button type="button" @click="resultDetail = item">查看详情</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>

  <template v-else>
    <h2>测试任务</h2>
    <p class="muted">一次任务可以带上多个文件夹里的样例。每条单独测试，评价会几条一起看。这里能看到当前状态和每条的耗时、评价。</p>
    <p v-if="!tasks.length" class="muted">还没有测试任务。</p>
    <div v-else class="table-wrap">
      <table class="plain">
        <thead>
          <tr>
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
            <td>{{ task.task_name || "—" }}</td>
            <td class="clip" :title="task.description">{{ task.description || "—" }}</td>
            <td>{{ task.created_at }}</td>
            <td>{{ task.status }}</td>
            <td>{{ progressText(task) }}</td>
            <td><button @click="openTask(task.id)">查看</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
  <p v-if="error" class="error">{{ error }}</p>

  <div v-if="pickOpen" class="mask" @click.self="closePick">
    <div class="dialog pick">
      <h3>选择数据</h3>
      <p class="muted">点开文件夹，再进未测试、测试未通过、测试通过。样例只能勾选，详情只能看。</p>
      <p>已选 {{ draftSelected.length }} / 50</p>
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
                :disabled="!folder.byStatus[statusName].length"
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
                    <th>现有回复</th>
                    <th>正确回复</th>
                    <th>备注</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in folder.byStatus[statusName]" :key="item.id">
                    <td>
                      <input
                        class="tick"
                        type="checkbox"
                        :checked="draftSelected.includes(item.id)"
                        :disabled="draftSelected.length >= 50 && !draftSelected.includes(item.id)"
                        @change="toggleSample(item.id)"
                      />
                    </td>
                    <td>{{ item.item_name }}</td>
                    <td>{{ item.sample_name }}</td>
                    <td class="clip" :title="item.dialogue">{{ item.dialogue || "—" }}</td>
                    <td class="clip" :title="item.current_text">{{ item.current_text || "—" }}</td>
                    <td class="clip" :title="item.expected_text">{{ item.expected_text }}</td>
                    <td class="clip" :title="item.note">{{ item.note || "—" }}</td>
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
        <button class="primary" @click="confirmPick">确定</button>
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
      <h3>样例 {{ resultDetail.sample_name }} · 重新测试结果</h3>
      <p class="muted">
        {{ resultDetail.folder_name }} · {{ resultDetail.sample_name }}
        · 处理 {{ processText(resultDetail) }}
        · 原有情况 {{ resultDetail.origin_status || "未测试" }}
      </p>
      <div class="detail-block">
        <h4>本次测试回复</h4>
        <div class="detail-text">{{ resultDetail.reply_text || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>本次评价</h4>
        <div class="detail-text">
          <template v-if="verdictLabel(resultDetail) === '—'">还没有评价</template>
          <template v-else>
            {{ verdictLabel(resultDetail) }}
            <template v-if="resultDetail.reason">：{{ resultDetail.reason }}</template>
          </template>
        </div>
      </div>
      <div class="detail-block">
        <h4>耗时</h4>
        <div class="detail-text">{{ secondsText(resultDetail.seconds) }}</div>
      </div>
      <p class="muted">下面是标记时留下的内容，方便对照。</p>
      <div class="detail-block">
        <h4>对话内容</h4>
        <div class="detail-text">{{ resultDetail.dialogue || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>标记时的现有回复</h4>
        <div class="detail-text">{{ resultDetail.current_text || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>正确回复</h4>
        <div class="detail-text">{{ resultDetail.expected_text || "—" }}</div>
      </div>
      <div class="detail-block">
        <h4>备注</h4>
        <div class="detail-text">{{ resultDetail.note || "—" }}</div>
      </div>
      <div class="toolbar">
        <button @click="resultDetail = null">关闭</button>
      </div>
    </div>
  </div>
</template>
