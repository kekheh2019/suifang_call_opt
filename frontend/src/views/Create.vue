<script setup>
import { onMounted, ref } from "vue";
import { api } from "../api";

const emit = defineEmits(["back", "done"]);

const form = ref({
  name: "",
  system_prompt: "",
  script_prompt: "",
});
const error = ref("");
const busy = ref(false);

async function load() {
  const meta = await api("/api/meta");
  form.value.system_prompt = meta.default_system_prompt || "";
}

async function register() {
  error.value = "";
  busy.value = true;
  try {
    const name = form.value.name.trim();
    await api("/api/scripts", { method: "POST", body: form.value });
    emit("done", name);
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
      <button @click="emit('back')">返回</button>
    </div>
    <h2>新建话术</h2>
    <p class="muted">填写名称、系统指令、话术指令。名称不能和已有话术重复。</p>
    <label>名称<input v-model="form.name" /></label>
    <label>系统指令<textarea v-model="form.system_prompt" style="min-height: 220px" /></label>
    <label>话术指令<textarea v-model="form.script_prompt" style="min-height: 160px" /></label>
    <div class="toolbar">
      <button class="primary" :disabled="busy" @click="register">注册</button>
    </div>
    <p v-if="error" class="error">{{ error }}</p>
  </section>
</template>
