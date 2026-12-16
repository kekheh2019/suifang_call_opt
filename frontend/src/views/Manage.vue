<script setup>
import { computed, onMounted, ref } from "vue";
import { api } from "../api";

const props = defineProps({
  notice: { type: String, default: "" },
});
const emit = defineEmits(["create", "open", "deleted"]);

const scripts = ref([]);
const keyword = ref("");
const query = ref("");
const error = ref("");
const message = ref(props.notice);
const busy = ref(false);
const pendingDelete = ref("");
const detail = ref(null);
const detailError = ref("");
const detailBusy = ref(false);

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
  pendingDelete.value = "";
}

async function openDetail(name) {
  detailError.value = "";
  detailBusy.value = true;
  try {
    detail.value = await api(`/api/scripts/${encodeURIComponent(name)}`);
  } catch (err) {
    detailError.value = err.message;
    detail.value = null;
  } finally {
    detailBusy.value = false;
  }
}

function closeDetail() {
  detail.value = null;
  detailError.value = "";
}

function askDelete(name) {
  error.value = "";
  pendingDelete.value = name;
}

function closeDelete() {
  if (!busy.value) pendingDelete.value = "";
}

async function remove() {
  const name = pendingDelete.value;
  if (!name) return;
  error.value = "";
  message.value = "";
  busy.value = true;
  try {
    await api(`/api/scripts/${encodeURIComponent(name)}`, { method: "DELETE" });
    pendingDelete.value = "";
    message.value = `「${name}」已删除。`;
    scripts.value = await api("/api/scripts");
    emit("deleted", name);
  } catch (err) {
    error.value = err.message;
  } finally {
    busy.value = false;
  }
}

onMounted(load);
</script>

<template>
  <section class="card">
    <div class="toolbar">
      <input
        v-model="keyword"
        placeholder="搜索名称"
        @keydown.enter="search"
      />
      <button class="primary" @click="search">查询</button>
      <button class="primary" @click="emit('create')">新建话术</button>
    </div>
    <div class="tip-box">输入名称后点查询；不输入再点查询，会显示全部。更新后的话术可点「查看详情」。</div>
    <p v-if="message" class="ok">{{ message }}</p>
    <p v-if="error && !pendingDelete" class="error">{{ error }}</p>
    <div v-if="!scripts.length" class="empty-state">还没有话术。点「新建话术」来注册第一套。</div>
    <div v-else-if="!shown.length" class="empty-state">没有找到名称里包含「{{ query }}」的话术。</div>
    <div v-else class="table-wrap">
      <table class="plain">
        <thead>
          <tr>
            <th>名称</th>
            <th>注册或更新时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in shown" :key="item.id || item.name">
            <td><strong>{{ item.name }}</strong></td>
            <td>{{ item.updated_at }}</td>
            <td class="actions">
              <button @click="openDetail(item.name)">查看详情</button>
              <button @click="emit('open', { page: 'test', name: item.name })">测试</button>
              <button @click="emit('open', { page: 'optimize', name: item.name })">优化</button>
              <button class="danger" @click="askDelete(item.name)">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <div v-if="detail || detailError" class="mask" @click.self="closeDetail">
    <div class="dialog wide" role="dialog" aria-modal="true">
      <h3>话术详情{{ detail ? ` · ${detail.name}` : "" }}</h3>
      <p v-if="detailBusy" class="muted">正在加载…</p>
      <p v-else-if="detailError" class="error">{{ detailError }}</p>
      <template v-else-if="detail">
        <p class="muted">最近更新：{{ detail.updated_at || "—" }}</p>
        <div class="detail-block">
          <h4>系统指令</h4>
          <div class="detail-text">{{ detail.system_prompt || "—" }}</div>
        </div>
        <div class="detail-block">
          <h4>话术指令</h4>
          <div class="detail-text">{{ detail.script_prompt || "—" }}</div>
        </div>
      </template>
      <div class="toolbar">
        <button @click="closeDetail">关闭</button>
      </div>
    </div>
  </div>

  <div v-if="pendingDelete" class="mask" @click.self="closeDelete">
    <div class="dialog" role="dialog" aria-modal="true">
      <h3>删除话术</h3>
      <p>确定删除「{{ pendingDelete }}」吗？删除后不能恢复。</p>
      <div class="toolbar">
        <button :disabled="busy" @click="closeDelete">取消</button>
        <button class="danger" :disabled="busy" @click="remove">确定删除</button>
      </div>
      <p v-if="error" class="error">{{ error }}</p>
    </div>
  </div>
</template>
