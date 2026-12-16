<script setup>
/** 标记数据：每个文件夹里分成未测试、测试未通过、测试通过、建议必测、已归档。一份样例只在其中一个。 */
import { onMounted, ref, watch } from "vue";
import { api } from "../api";
import MarkedCreate from "./MarkedCreate.vue";
import TestTasks from "./TestTasks.vue";

const props = defineProps({
  name: { type: String, required: true },
});

const statuses = ["未测试", "测试未通过", "测试通过", "建议必测", "已归档"];
const folders = ref([]);
const samples = ref([]);
const counts = ref({ 未测试: 0, 测试未通过: 0, 测试通过: 0, 建议必测: 0, 已归档: 0 });
const moveTarget = ref("建议必测");
const folderName = ref("");
const folder = ref("");
const status = ref("未测试");
const creating = ref(false);
const showTasks = ref(false);
const error = ref("");
const busy = ref(false);
const pending = ref(null);
const detail = ref(null);
const detailForm = ref({ current_text: "", expected_text: "", note: "", patient_name: "", patient_info: "" });
const detailOrigin = ref({ current_text: "", expected_text: "", note: "", patient_name: "", patient_info: "" });
const detailError = ref("");
const confirmClose = ref(false);
const regenBusy = ref(false);
const hasName = ref(false);
const hasPatientInfo = ref(false);
const nameVar = "{{name}}";
const infoVar = "{{patient_info}}";

async function loadScriptFlags() {
  const script = await api(`/api/scripts/${encodeURIComponent(props.name)}`);
  hasName.value = Boolean(script.has_name);
  hasPatientInfo.value = Boolean(script.has_patient_info);
}

async function loadFolders() {
  error.value = "";
  folders.value = await api(`/api/scripts/${encodeURIComponent(props.name)}/marked-folders`);
}

async function loadItems() {
  error.value = "";
  const data = await api(
    `/api/scripts/${encodeURIComponent(props.name)}/marked-folders/${encodeURIComponent(folder.value)}/items?status=${encodeURIComponent(status.value)}`,
  );
  samples.value = data.samples || [];
  counts.value = data.counts || counts.value;
}

async function addFolder() {
  error.value = "";
  busy.value = true;
  try {
    await api(`/api/scripts/${encodeURIComponent(props.name)}/marked-folders`, {
      method: "POST",
      body: { name: folderName.value },
    });
    folderName.value = "";
    await loadFolders();
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

function openFolder(name) {
  error.value = "";
  status.value = "未测试";
  folder.value = name;
  creating.value = false;
}

function pickStatus(next) {
  status.value = next;
  loadItems().catch((err) => {
    error.value = err.message;
  });
}

function backToFolders() {
  error.value = "";
  folder.value = "";
  creating.value = false;
  samples.value = [];
  loadFolders().catch((err) => {
    error.value = err.message;
  });
}

function detailFields(item) {
  return {
    current_text: item.current_text || "",
    expected_text: item.expected_text || "",
    note: item.note || "",
    patient_name: item.patient_name || "",
    patient_info: item.patient_info || "",
  };
}

function detailDirty() {
  const now = detailForm.value;
  const origin = detailOrigin.value;
  return now.current_text !== origin.current_text
    || now.expected_text !== origin.expected_text
    || now.note !== origin.note
    || now.patient_name !== origin.patient_name
    || now.patient_info !== origin.patient_info;
}

function openDetail(item) {
  detail.value = item;
  detailForm.value = detailFields(item);
  detailOrigin.value = detailFields(item);
  detailError.value = "";
  confirmClose.value = false;
  regenBusy.value = false;
  moveTarget.value = item.status === "建议必测" ? "已归档" : "建议必测";
}

async function regenerateCurrentReply() {
  if (!detail.value) return;
  detailError.value = "";
  regenBusy.value = true;
  try {
    const result = await api(
      `/api/scripts/${encodeURIComponent(props.name)}/marked-folders/${encodeURIComponent(folder.value)}/items/${encodeURIComponent(detail.value.item_name)}/labels/${detail.value.id}/regenerate-reply`,
      { method: "POST", body: {} },
    );
    detailForm.value = {
      ...detailForm.value,
      current_text: result.current_text || "",
    };
  } catch (err) {
    detailError.value = err.message;
  } finally {
    regenBusy.value = false;
  }
}

async function moveDetail() {
  if (!detail.value) return;
  detailError.value = "";
  if (detailDirty()) {
    detailError.value = "请先保存或取消当前修改，再移动目录";
    return;
  }
  if (!moveTarget.value || moveTarget.value === (detail.value.status || status.value)) {
    detailError.value = "请选择另一个目录";
    return;
  }
  busy.value = true;
  try {
    const saved = await api(
      `/api/scripts/${encodeURIComponent(props.name)}/marked-folders/${encodeURIComponent(folder.value)}/items/${encodeURIComponent(detail.value.item_name)}/labels/${detail.value.id}`,
      {
        method: "PUT",
        body: { status: moveTarget.value },
      },
    );
    detail.value = null;
    confirmClose.value = false;
    await loadItems();
  } catch (err) {
    detailError.value = err.message;
  } finally {
    busy.value = false;
  }
}

function closeDetail() {
  if (detailDirty()) {
    confirmClose.value = true;
    return;
  }
  detail.value = null;
}

async function saveDetail(andClose) {
  detailError.value = "";
  if (!(detailForm.value.expected_text || "").trim()) {
    detailError.value = "正确回复不能为空";
    confirmClose.value = false;
    return false;
  }
  busy.value = true;
  try {
    const saved = await api(
      `/api/scripts/${encodeURIComponent(props.name)}/marked-folders/${encodeURIComponent(folder.value)}/items/${encodeURIComponent(detail.value.item_name)}/labels/${detail.value.id}`,
      {
        method: "PUT",
        body: {
          current_text: detailForm.value.current_text,
          expected_text: detailForm.value.expected_text,
          note: detailForm.value.note,
          ...(hasName.value ? { patient_name: detailForm.value.patient_name } : {}),
          ...(hasPatientInfo.value ? { patient_info: detailForm.value.patient_info } : {}),
        },
      },
    );
    const next = {
      current_text: saved.current_text || "",
      expected_text: saved.expected_text || "",
      note: saved.note || "",
      patient_name: saved.patient_name ?? detailForm.value.patient_name ?? "",
      patient_info: saved.patient_info ?? detailForm.value.patient_info ?? "",
    };
    detailForm.value = next;
    detailOrigin.value = { ...next };
    detail.value = { ...detail.value, ...next, updated_at: saved.updated_at };
    await loadItems();
    confirmClose.value = false;
    if (andClose) detail.value = null;
    return true;
  } catch (err) {
    detailError.value = err.message;
    confirmClose.value = false;
    return false;
  } finally {
    busy.value = false;
  }
}

function discardDetail() {
  confirmClose.value = false;
  detail.value = null;
}

function askDelete(kind, name, extra) {
  error.value = "";
  pending.value = extra ? { kind, name, ...extra } : { kind, name };
}

function closeDelete() {
  pending.value = null;
}

async function confirmDelete() {
  if (!pending.value) return;
  busy.value = true;
  error.value = "";
  const current = pending.value;
  try {
    if (current.kind === "folder") {
      await api(
        `/api/scripts/${encodeURIComponent(props.name)}/marked-folders/${encodeURIComponent(current.name)}`,
        { method: "DELETE" },
      );
      await loadFolders();
    } else if (current.kind === "sample") {
      await api(
        `/api/scripts/${encodeURIComponent(props.name)}/marked-folders/${encodeURIComponent(folder.value)}/items/${encodeURIComponent(current.itemName)}/labels/${current.labelId}`,
        { method: "DELETE" },
      );
      await loadItems();
    } else {
      await api(
        `/api/scripts/${encodeURIComponent(props.name)}/marked-folders/${encodeURIComponent(folder.value)}/items/${encodeURIComponent(current.name)}`,
        { method: "DELETE" },
      );
      await loadItems();
    }
    pending.value = null;
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function onCreated() {
  creating.value = false;
  status.value = "未测试";
  await loadItems();
}

watch(folder, (value) => {
  if (!value) return;
  loadItems().catch((err) => {
    error.value = err.message;
  });
});

watch(
  () => props.name,
  () => {
    folder.value = "";
    creating.value = false;
    showTasks.value = false;
    Promise.all([loadFolders(), loadScriptFlags()]).catch((err) => {
      error.value = err.message;
    });
  },
);

onMounted(() => {
  Promise.all([loadFolders(), loadScriptFlags()]).catch((err) => {
    error.value = err.message;
  });
});
</script>

<template>
  <MarkedCreate
    v-if="creating"
    :script-name="name"
    :folder="folder"
    @back="creating = false"
    @done="onCreated"
  />

  <TestTasks v-else-if="showTasks" :name="name" @back="showTasks = false" />

  <template v-else-if="folder">
    <div class="toolbar">
      <button @click="backToFolders">返回文件夹</button>
      <button class="primary" @click="creating = true">新建</button>
      <button @click="showTasks = true">测试任务</button>
    </div>
    <p>当前文件夹：{{ folder }}</p>
    <p class="muted">每一行是一条样例。同一个序号有多条标记时，名称是 1-1、1-2。新建的先放在未测试。测完后，未测试的会进测试通过或测试未通过。可在详情里挪到建议必测或已归档。</p>
    <div class="tabs">
      <button
        v-for="item in statuses"
        :key="item"
        type="button"
        :class="{ active: status === item }"
        @click="pickStatus(item)"
      >
        {{ item }} {{ counts[item] || 0 }}
      </button>
    </div>
    <p v-if="!samples.length" class="muted">「{{ status }}」里还没有标记。</p>
    <div v-else class="table-wrap">
      <table class="plain">
        <thead>
          <tr>
            <th>序号</th>
            <th>名称</th>
            <th v-if="hasName">患者姓名</th>
            <th v-if="hasPatientInfo">患者信息</th>
            <th>对话内容</th>
            <th>现有回复</th>
            <th>正确回复</th>
            <th>备注</th>
            <th>保存时间</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in samples" :key="item.id">
            <td>{{ item.item_name }}</td>
            <td>{{ item.sample_name }}</td>
            <td v-if="hasName" class="clip" :title="item.patient_name || ''">{{ item.patient_name || "—" }}</td>
            <td v-if="hasPatientInfo" class="clip" :title="item.patient_info || ''">{{ item.patient_info || "—" }}</td>
            <td class="clip" :title="item.dialogue">{{ item.dialogue || "—" }}</td>
            <td class="clip" :title="item.current_text">{{ item.current_text || "—" }}</td>
            <td class="clip" :title="item.expected_text">{{ item.expected_text }}</td>
            <td class="clip" :title="item.note">{{ item.note || "—" }}</td>
            <td>{{ item.updated_at }}</td>
            <td class="actions">
              <button @click="openDetail(item)">查看详情</button>
              <button class="danger" @click="askDelete('sample', item.sample_name, { itemName: item.item_name, labelId: item.id })">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="error" class="error">{{ error }}</p>
  </template>

  <template v-else>
    <p class="muted">每条话术都有一个「默认」文件夹。也可以再新建别的文件夹。点进去后，里面分成未测试、测试未通过、测试通过、建议必测、已归档。一份样例同一时间只在其中一个目录。</p>
    <div class="toolbar">
      <input v-model="folderName" placeholder="文件夹名称" @keydown.enter="addFolder" />
      <button class="primary" :disabled="busy" @click="addFolder">新建文件夹</button>
      <button @click="showTasks = true">测试任务</button>
    </div>
    <table v-if="folders.length" class="plain">
      <thead>
        <tr>
          <th>文件夹</th>
          <th>更新时间</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in folders" :key="item.id">
          <td>
            <button class="link" @click="openFolder(item.name)">{{ item.name }}</button>
          </td>
          <td>{{ item.updated_at }}</td>
          <td class="actions">
            <button v-if="item.name !== '默认'" class="danger" @click="askDelete('folder', item.name)">删除</button>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="error" class="error">{{ error }}</p>
  </template>

  <div v-if="detail" class="mask" @click.self="closeDetail">
    <div class="dialog wide">
      <h3>样例 {{ detail.sample_name }}</h3>
      <p class="muted">序号 {{ detail.item_name }} · 当前目录 {{ detail.status || status }} · {{ detail.updated_at }}</p>
      <div v-if="hasName || hasPatientInfo" class="pair detail-block">
        <label v-if="hasName">
          <h4>患者姓名</h4>
          <input v-model="detailForm.patient_name" :placeholder="`对应 ${nameVar}，可不填`" @input="detailError = ''" />
        </label>
        <label v-if="hasPatientInfo">
          <h4>患者信息</h4>
          <input v-model="detailForm.patient_info" :placeholder="`对应 ${infoVar}，可不填`" @input="detailError = ''" />
        </label>
      </div>
      <div class="detail-block">
        <h4>对话内容</h4>
        <div class="detail-text">{{ detail.dialogue || "—" }}</div>
      </div>
      <div class="detail-block">
        <div class="toolbar" style="margin-bottom: 6px">
          <h4 style="margin: 0; flex: 1">现有回复</h4>
          <button type="button" :disabled="busy || regenBusy" @click="regenerateCurrentReply">
            {{ regenBusy ? "正在生成…" : "按当前话术生成新回复" }}
          </button>
        </div>
        <textarea v-model="detailForm.current_text" @input="detailError = ''" />
        <p class="muted">话术更新后可点按钮生成新内容，核对后再改正确回复并保存。</p>
      </div>
      <label class="detail-block">
        <h4>正确回复</h4>
        <textarea v-model="detailForm.expected_text" placeholder="必填" @input="detailError = ''" />
      </label>
      <label class="detail-block">
        <h4>备注</h4>
        <textarea v-model="detailForm.note" placeholder="可以不填" @input="detailError = ''" />
      </label>
      <div class="detail-block">
        <h4>移动目录</h4>
        <p class="muted">五个目录互斥。未测试、测试通过、测试未通过可以挪进建议必测或已归档；也可以再挪回去。</p>
        <div class="toolbar">
          <select v-model="moveTarget">
            <option v-for="item in statuses" :key="item" :value="item" :disabled="item === (detail.status || status)">
              {{ item }}
            </option>
          </select>
          <button :disabled="busy" @click="moveDetail">移到这里</button>
        </div>
      </div>
      <p v-if="detailError" class="error">{{ detailError }}</p>
      <div class="toolbar">
        <button class="primary" :disabled="busy" @click="saveDetail(false)">{{ busy ? "正在保存…" : "保存" }}</button>
        <button :disabled="busy" @click="closeDetail">关闭</button>
      </div>
    </div>
  </div>

  <div v-if="confirmClose" class="mask upper">
    <div class="dialog">
      <h3>有修改内容</h3>
      <p>内容有改动，是否保存？</p>
      <div class="toolbar">
        <button class="primary" :disabled="busy" @click="saveDetail(true)">保存</button>
        <button :disabled="busy" @click="discardDetail">不保存</button>
      </div>
    </div>
  </div>

  <div v-if="pending" class="mask">
    <div class="dialog">
      <h3>删除</h3>
      <p v-if="pending.kind === 'folder'">确定删除文件夹「{{ pending.name }}」吗？里面的标记会一起删掉，删除后不能恢复。</p>
      <p v-else-if="pending.kind === 'sample'">确定删除样例「{{ pending.name }}」吗？删除后不能恢复。</p>
      <p v-else>确定删除「{{ pending.name }}」吗？删除后不能恢复。</p>
      <div class="toolbar">
        <button :disabled="busy" @click="closeDelete">取消</button>
        <button class="danger" :disabled="busy" @click="confirmDelete">确定删除</button>
      </div>
      <p v-if="error" class="error">{{ error }}</p>
    </div>
  </div>
</template>
