<script setup>
/** 顶部「使用说明」：读本地 Markdown，带截图逐步教怎么用。 */
import { computed, onMounted, ref, watch } from "vue";
import { renderMarkdown } from "../markdown";

const props = defineProps({
  open: { type: Boolean, default: false },
});
const emit = defineEmits(["close"]);

const raw = ref("");
const error = ref("");
const loading = ref(false);
const html = computed(() => renderMarkdown(raw.value, { base: "/guide" }));

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const response = await fetch(`/guide/使用说明.md?t=${Date.now()}`);
    if (!response.ok) throw new Error("没有找到使用说明文件");
    raw.value = await response.text();
  } catch (err) {
    error.value = err.message || "加载失败";
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.open,
  (value) => {
    if (value && !raw.value && !loading.value) load();
  },
);

onMounted(() => {
  if (props.open) load();
});
</script>

<template>
  <div v-if="open" class="mask help-mask" @click.self="emit('close')">
    <div class="dialog help-dialog" role="dialog" aria-modal="true">
      <header class="help-head">
        <div>
          <h2>使用说明</h2>
          <p class="muted">从注册话术到测试、标记、优化，按步骤点着看就行。</p>
        </div>
        <div class="toolbar">
          <button type="button" @click="load" :disabled="loading">刷新</button>
          <button type="button" class="primary" @click="emit('close')">关闭</button>
        </div>
      </header>
      <p v-if="loading" class="muted">正在加载说明…</p>
      <p v-else-if="error" class="error">{{ error }}</p>
      <article v-else class="help-body" v-html="html" />
    </div>
  </div>
</template>
