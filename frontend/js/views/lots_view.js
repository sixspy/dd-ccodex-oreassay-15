window.OALots = {
  props: ["refreshKey"],
  data() {
    return {
      rows: [], drafts: [], mines: [], err: "", loading: false, filter: "",
      form: { code: "", mine_id: "", ore_kind: "", gross_tonnes: 1000, note: "" },
      shadowForm: { code: "", mine_id: "", ore_kind: "", gross_tonnes: 500, note: "" },
      busy: null,
    };
  },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    },
    inactiveMines() {
      return this.mines.filter((m) => m.status === "inactive");
    },
    activeMines() {
      return this.mines.filter((m) => m.status !== "inactive");
    }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try {
        const [lots, drafts, mines] = await Promise.all([
          OAApi.lots(), OAApi.shadowDrafts(), OAApi.mines(),
        ]);
        this.rows = lots; this.drafts = drafts; this.mines = mines; this.err = "";
      } catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    rowClass(row) {
      const s = row.status;
      if (s === "sealed" || s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running") return "row-warn";
      if (s === "rejected" || s === "voided") return "row-bad";
      return "";
    },
    mineCode(id) {
      const m = this.mines.find((x) => x.id === id);
      return m ? m.code : id;
    },
    async openFormal() {
      this.busy = "formal"; this.err = "";
      try {
        await OAApi.createLot({ ...this.form, mine_id: Number(this.form.mine_id), gross_tonnes: Number(this.form.gross_tonnes) });
        this.form = { code: "", mine_id: "", ore_kind: "", gross_tonnes: 1000, note: "" };
        await this.load();
        this.$root.refreshKey++;
      } catch (e) { this.err = e.message; }
      finally { this.busy = null; }
    },
    async openShadow() {
      this.busy = "shadow"; this.err = "";
      try {
        await OAApi.createShadowDraft({ ...this.shadowForm, mine_id: Number(this.shadowForm.mine_id), gross_tonnes: Number(this.shadowForm.gross_tonnes) });
        this.shadowForm = { code: "", mine_id: "", ore_kind: "", gross_tonnes: 500, note: "" };
        await this.load();
        this.$root.refreshKey++;
      } catch (e) { this.err = e.message; }
      finally { this.busy = null; }
    },
    async promote(d) {
      this.busy = "p" + d.id; this.err = "";
      try {
        await OAApi.promoteShadowDraft(d.id);
        await this.load();
        this.$root.refreshKey++;
      } catch (e) { this.err = e.message; }
      finally { this.busy = null; }
    }
  },
  template: `
  <div class="view-lots">
    <div class="view-head">
      <h2 class="section-title">矿批台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>

    <section class="panel">
      <h3>正式开批（在役矿山）</h3>
      <div class="form-grid">
        <label>批号<input v-model="form.code" placeholder="LOT-…" /></label>
        <label>矿山
          <select v-model="form.mine_id">
            <option value="">选择在役矿山</option>
            <option v-for="m in activeMines" :key="m.id" :value="m.id">{{ m.code }}（{{ m.status }}）</option>
          </select>
        </label>
        <label>矿种<input v-model="form.ore_kind" /></label>
        <label>毛吨<input type="number" v-model.number="form.gross_tonnes" /></label>
        <button type="button" class="btn primary" :disabled="busy === 'formal'" @click="openFormal">开正式批</button>
      </div>
    </section>

    <section class="panel mine-off-banner">
      <h3>影子批草案（仅停役矿山 · 正式批区零改）</h3>
      <div class="form-grid">
        <label>批号<input v-model="shadowForm.code" placeholder="停矿山开批意图…" /></label>
        <label>停役矿山
          <select v-model="shadowForm.mine_id">
            <option value="">选择停役矿山</option>
            <option v-for="m in inactiveMines" :key="m.id" :value="m.id">{{ m.code }}（inactive）</option>
          </select>
        </label>
        <label>矿种<input v-model="shadowForm.ore_kind" /></label>
        <label>毛吨<input type="number" v-model.number="shadowForm.gross_tonnes" /></label>
        <button type="button" class="btn ghost" :disabled="busy === 'shadow'" @click="openShadow">落影子草案</button>
      </div>
      <table class="data-table" v-if="drafts.length">
        <thead><tr><th>code</th><th>mine_code</th><th>ore_kind</th><th>gross_tonnes</th><th>status</th><th>升正</th></tr></thead>
        <tbody>
          <tr v-for="d in drafts" :key="d.id" class="row-warn">
            <td>{{ d.code }}</td><td>{{ d.mine_code }}</td><td>{{ d.ore_kind }}</td><td>{{ d.gross_tonnes }}</td>
            <td><span class="status-pill st-shadow_draft">{{ d.status }}</span></td>
            <td><button type="button" class="btn ghost btn-sm" :disabled="busy === 'p' + d.id" @click="promote(d)">复役后原子升正</button></td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-else>暂无待复役影子草案。影子批不并入正式矿批册，禁冒充正式。</p>
    </section>

    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>mine_name</th><th>ore_kind</th><th>gross_tonnes</th><th>status</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.mine_name }}</td><td>{{ row.ore_kind }}</td><td>{{ row.gross_tonnes }}</td><td>{{ row.status }}</td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条正式批 · 接口 /api/lots（影子草案独立，不计入）</p>
    </div>
    <section class="panel help">
      <h3>业务提示（停矿开批闸案 oreassay-15）</h3>
      <p>矿山停用后禁止新开矿批：停矿山正式开批整笔拒写；开批意图只落影子草案，复役后原子升正。</p>
      <p>矿批取样后须先封样冻结，才能出具正式品位证并回写交割吨位。</p>
    </section>
  </div>`
};
