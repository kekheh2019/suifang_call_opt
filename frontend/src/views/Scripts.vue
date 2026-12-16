<script setup>
import { onMounted, ref } from "vue";
import { api } from "../api";

const list = ref([]);
const current = ref("");
const form = ref({ name: "", system_prompt: "", script_prompt: "" });
const originalName = ref("");
const error = ref("");
const history = ref([]);
const defaultPrompt = ref("");

async function loadList() {
  list.value = await api("/api/scripts");
}

async function loadMeta() {
  const meta = await api("/api/meta");
  defaultPrompt.value = meta.default_system_prompt;
}

function blank() {
  current.value = "";
  originalName.value = "";
  form.value = { name: "", system_prompt: defaultPrompt.value, script_prompt: "" };
  history.value = [];
  error.value = "";
}

async function openScript(name) {
  error.value = "";
  const data = await api(`/api/scripts/${encodeURIComponent(name)}`);
  current.value = name;
  originalName.value = name;
  form.value = { name: data.name, system_prompt: data.system_prompt, script_prompt: data.script_prompt };
  history.value = await api(`/api/scripts/${encodeURIComponent(name)}/history`);
}

async function save() {
  error.value = "";
  try {
    if (!originalName.value) {
      await api("/api/scripts", { method: "POST", body: form.value });
    } else {
      await api(`/api/scripts/${encodeURIComponent(originalName.value)}`, { method: "PUT", body: form.value });
    }
    await loadList();
    await openScript(form.value.name.trim());
  } catch (err) {
    error.value = err.message;
  }
}

async function remove() {
  if (!originalName.value) return;
  if (!window.confirm(`删除「${originalName.value}」？它的集合、样例和历史话术会一起删除。`)) return;
  await api(`/api/scripts/${encodeURIComponent(originalName.value)}`, { method: "DELETE" });
  await loadList();
  blank();
}

async function restore(id) {
  await api(`/api/scripts/${encodeURIComponent(originalName.value)}/history/${id}/restore`, { method: "POST", body: {} });
  await openScript(originalName.value);
}

onMounted(async () => {
  await loadMeta();
  await loadList();
  blank();
});
</script>

<template>
  <div class="split">
    <aside class="card list">
      <button class="primary" @click="blank">新建话术</button>
      <button
        v-for="item in list"
        :key="item.name"
        class="item"
        :class="{ active: item.name === current }"
        @click="openScript(item.name)"
      >
        <strong>{{ item.name }}</strong>
        <div class="muted">{{ item.updated_at }}</div>
      </button>
    </aside>
    <section class="card">
      <h2>{{ originalName ? "编辑话术" : "注册话术" }}</h2>
      <p class="muted">只有三项：名称、系统 prompt、话术 prompt。名称不能重复。</p>
      <label>话术名称<input v-model="form.name" /></label>
      <label>系统 prompt<textarea v-model="form.system_prompt" style="min-height: 220px" /></label>
      <label>话术 prompt<textarea v-model="form.script_prompt" style="min-height: 180px" /></label>
      <div class="toolbar">
        <button class="primary" @click="save">保存</button>
        <button v-if="originalName" class="danger" @click="remove">删除</button>
      </div>
      <p v-if="error" class="error">{{ error }}</p>
      <div v-if="history.length">
        <h3>旧话术</h3>
        <div v-for="item in history" :key="item.id" class="sample">
          <div>{{ item.created_at }} · {{ item.note }}</div>
          <pre class="muted">{{ item.script_prompt }}</pre>
          <button @click="restore(item.id)">找回这条</button>
        </div>
      </div>
    </section>
  </div>
</template>
