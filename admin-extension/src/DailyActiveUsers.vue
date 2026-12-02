<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { RefreshCw } from 'lucide-vue-next';
import { useTask } from './api';
import type { Gateway } from './types';

const props = defineProps<{ api: Gateway }>();
const { busy, error, run } = useTask();
const rows = ref<{ date: string; dau: number }[]>([]);

async function load() {
  rows.value = (await props.api('analytics.daily_active')).items;
}
onMounted(() => run(load));
</script>

<template>
  <section class="workspace-section" :aria-busy="busy">
    <div class="section-heading">
      <h2>日活</h2>
      <button class="icon" title="刷新" aria-label="刷新日活" :disabled="busy" @click="run(load)">
        <RefreshCw :size="17" />
      </button>
    </div>
    <p class="muted">显示近 30 天内已汇总的日期。每天按触发过登录事件的账号去重。</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div class="table-scroll">
      <table>
        <thead><tr><th scope="col">日期</th><th scope="col">登录人数</th></tr></thead>
        <tbody>
          <tr v-for="row in rows" :key="row.date"><td>{{ row.date }}</td><td>{{ row.dau }}</td></tr>
          <tr v-if="!rows.length && !error">
            <td colspan="2" class="empty">{{ busy ? '加载中' : '暂无已汇总的日活数据' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
