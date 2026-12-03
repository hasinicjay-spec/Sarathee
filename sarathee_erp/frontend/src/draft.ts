import { onMounted, watch, type Ref } from "vue";

export function useDraft<T>(key: string, state: Ref<T>) {
  onMounted(() => {
    const saved = localStorage.getItem(key);
    if (!saved) return;
    try {
      state.value = JSON.parse(saved) as T;
    } catch {
      localStorage.removeItem(key);
    }
  });
  watch(
    state,
    (value) => {
      localStorage.setItem(key, JSON.stringify(value));
    },
    { deep: true },
  );
}
