window.OAMines = {
  props: ["refreshKey"],
  data() {
    return { rows: [], err: "", loading: false, filter: "", busy: null };
  },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    },
    inactiveCount() {
      return this.rows.filter((r) => r.status === "inactive").length;
    }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try { this.rows = await OAApi.mines(); this.err = ""; }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    rowClass(row) {
      const s = row.status;
      // oreassay-15：inactive 停役不得闪绿，按红档渲染
      if (s === "inactive" || s === "rejected" || s === "voided") return "row-bad";
      if (s === "sealed" || s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running" || s === "suspended") return "row-warn";
      return "";
    },
    fmtDay(ts) {
      if (!ts) return "—";
      return new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false });
    },
    async decommission(row) {
      this.busy = row.id; this.err = "";
      try {
        await OAApi.decommissionMine(row.id);
        await this.load();
        this.$root.refreshKey++;
      } catch (e) { this.err = e.message; }
      finally { this.busy = null; }
    },
    async recommission(row) {
      this.busy = row.id; this.err = "";
      try {
        await OAApi.recommissionMine(row.id);
        await this.load();
        this.$root.refreshKey++;
      } catch (e) { this.err = e.message; }
      finally { this.busy = null; }
    }
  },
  template: `
  <div class="view-mines">
    <div class="view-head">
      <h2 class="section-title">矿山台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <section class="panel mine-off-banner" v-if="inactiveCount > 0">
      <h3>停役批流封（oreassay-15）</h3>
      <p>当前 {{ inactiveCount }} 座矿山停役：矿山停用后禁止新开矿批，调度禁止偷开 LOT；
        开批意图仅可落影子批草案，正式批区零改，待复役后原子升正。</p>
    </section>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>name</th><th>region</th><th>ore_kind</th><th>capacity_tpy</th><th>status</th><th>停役日</th><th>停矿开批闸</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.name }}</td><td>{{ row.region }}</td><td>{{ row.ore_kind }}</td><td>{{ row.capacity_tpy }}</td>
            <td><span class="status-pill" :class="'st-' + row.status">{{ row.status }}</span></td>
            <td>{{ fmtDay(row.inactive_at) }}</td>
            <td>
              <button type="button" class="btn ghost btn-sm" v-if="row.status !== 'inactive'"
                :disabled="busy === row.id" @click="decommission(row)">停役（批流止）</button>
              <button type="button" class="btn primary btn-sm" v-else
                :disabled="busy === row.id" @click="recommission(row)">复役（撤停役令）</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/mines</p>
    </div>
    <section class="panel help">
      <h3>当班说明册（停矿口径）</h3>
      <p>矿山停＝批流止：inactive 矿山不得落新批，拒开留痕写矿山码与停役日；影子批不得冒充正式批。</p>
      <p>矿批取样后须先封样冻结，才能出具正式品位证并回写交割吨位；扣湿锁定后方可发运放行。</p>
    </section>
  </div>`
};
