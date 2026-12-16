<script setup>
import { ref } from "vue";
import Manage from "./views/Manage.vue";
import Create from "./views/Create.vue";
import Test from "./views/Test.vue";
import OptimizeTasks from "./views/OptimizeTasks.vue";
import HelpGuide from "./views/HelpGuide.vue";

const page = ref("manage");
const currentName = ref("");
const notice = ref("");
const optimizeStartCreate = ref(false);
const optimizeKey = ref(0);
const helpOpen = ref(false);

function openScript({ page: next, name }) {
  notice.value = "";
  currentName.value = name;
  if (next === "optimize") {
    optimizeStartCreate.value = true;
    optimizeKey.value += 1;
  }
  page.value = next;
}

function openTestMenu() {
  notice.value = "";
  currentName.value = "";
  page.value = "test";
}

function openOptimizeMenu() {
  notice.value = "";
  currentName.value = "";
  optimizeStartCreate.value = false;
  optimizeKey.value += 1;
  page.value = "optimize";
}

function openCreate() {
  notice.value = "";
  page.value = "create";
}

function backToList() {
  page.value = "manage";
}

function onCreated(name) {
  notice.value = `「${name}」已注册。`;
  page.value = "manage";
}

function forgetScript(name) {
  if (currentName.value === name) currentName.value = "";
}
</script>

<template>
  <div class="layout">
    <aside class="sider">
      <div class="brand">
        <p class="brand-mark">随访</p>
        <h1>话术优化</h1>
        <p class="brand-tip">测一测 · 改一改 · 再确认</p>
      </div>
      <nav>
        <button :class="{ active: page === 'manage' || page === 'create' }" @click="backToList">
          话术管理
        </button>
        <button :class="{ active: page === 'test' }" @click="openTestMenu">话术测试</button>
        <button :class="{ active: page === 'optimize' }" @click="openOptimizeMenu">话术优化</button>
      </nav>
      <button type="button" class="help-entry" @click="helpOpen = true">使用说明</button>
    </aside>
    <main class="main">
      <header class="topbar">
        <div>
          <h2 class="topbar-title">
            <template v-if="page === 'manage' || page === 'create'">话术管理</template>
            <template v-else-if="page === 'test'">话术测试</template>
            <template v-else-if="page === 'optimize'">话术优化</template>
            <template v-else>页面</template>
          </h2>
          <p class="muted topbar-sub">
            <template v-if="page === 'manage'">注册、查看、测试或优化一套话术</template>
            <template v-else-if="page === 'create'">填写名称和两段指令，完成注册</template>
            <template v-else-if="page === 'test'">未标记试跑，或进标记数据、测试任务</template>
            <template v-else-if="page === 'optimize'">选样例自动测改；确认后才替换话术</template>
          </p>
        </div>
        <button type="button" class="ghost" @click="helpOpen = true">查看使用说明</button>
      </header>

      <Manage
        v-if="page === 'manage'"
        :notice="notice"
        @create="openCreate"
        @open="openScript"
        @deleted="forgetScript"
      />
      <Create v-else-if="page === 'create'" @back="backToList" @done="onCreated" />
      <Test v-else-if="page === 'test'" :name="currentName" @pick="currentName = $event" />
      <section v-else-if="page === 'optimize'" class="card panel">
        <OptimizeTasks
          :key="optimizeKey"
          :name="currentName"
          :start-create="optimizeStartCreate"
          @back="openOptimizeMenu"
        />
      </section>
      <section v-else class="card">
        <div class="toolbar">
          <button @click="backToList">返回</button>
        </div>
        <p class="muted">没有找到这一页。</p>
      </section>
    </main>
    <HelpGuide :open="helpOpen" @close="helpOpen = false" />
  </div>
</template>
