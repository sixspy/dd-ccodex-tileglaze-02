const MesRunsView = {
  props: ["api"],
  data() {
    return {
      items: [],
      summary: {},
      filters: { status: "", q: "", car: "" },
      sortKey: "id",
      sortDir: -1,
      expandedId: null,
      detail: null,
      loading: false,
      err: "",
    };
  },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      this.err = "";
      try {
        const q = new URLSearchParams();
        if (this.filters.status) q.set("status", this.filters.status);
        if (this.filters.q) q.set("q", this.filters.q);
        if (this.filters.car) q.set("car", this.filters.car);
        const r = await this.api("/api/mes/runs?" + q.toString());
        this.items = r.items || [];
        this.summary = r.summary || {};
      } catch (e) { this.err = String(e.message || e); }
      finally { this.loading = false; }
    },
    sortedItems() {
      const k = this.sortKey;
      const d = this.sortDir;
      return [...this.items].sort((a, b) => {
        const av = a[k] ?? "";
        const bv = b[k] ?? "";
        if (av < bv) return -1 * d;
        if (av > bv) return 1 * d;
        return 0;
      });
    },
  setSort(key) {
      if (this.sortKey === key) this.sortDir *= -1;
      else { this.sortKey = key; this.sortDir = 1; }
    },
    async toggleRow(row) {
      if (this.expandedId === row.id) {
        this.expandedId = null;
        this.detail = null;
        return;
      }
      this.expandedId = row.id;
      try {
        this.detail = await this.api("/api/mes/runs/" + row.id);
      } catch (e) {
        this.detail = { error: String(e.message || e) };
      }
    },
    statusLabel(s) {
      const m = {
        draft: "草稿", spraying: "淋釉中", kiln_wait: "待进窑",
        kiln_in: "窑内", kiln_out: "已出窑", qc_pass: "合格", qc_hold: "扣留", closed: "结案",
      };
      return m[s] || s;
    },
  },
  template: `
  <section>
    <div class="mes-filter-bar">
      <label>状态<select v-model="filters.status"><option value="">全部</option>
        <option v-for="s in ['draft','spraying','kiln_wait','kiln_in','kiln_out','qc_pass','qc_hold','closed']" :key="s" :value="s">{{ statusLabel(s) }}</option>
      </select></label>
      <label>窑车号<input v-model="filters.car" placeholder="如 K-08" /></label>
      <label>关键词<input v-model="filters.q" placeholder="批次号/釉号" /></label>
      <button @click="load">查询</button>
    </div>
    <p v-if="loading">加载中…</p>
    <p class="err" v-if="err">{{ err }}</p>
    <div class="mes-table-wrap" v-if="!loading">
      <table class="mes-data">
        <thead>
          <tr>
            <th @click="setSort('run_no')">批次号</th>
            <th @click="setSort('car_no')">窑车</th>
            <th @click="setSort('status')">状态</th>
            <th @click="setSort('viscosity_cp')">粘度cP</th>
            <th @click="setSort('wet_g')">湿釉g</th>
            <th>釉号</th>
            <th @click="setSort('created_at')">创建</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in sortedItems()" :key="row.id">
            <tr class="data-row" @click="toggleRow(row)">
              <td>{{ row.run_no }}</td>
              <td>{{ row.car_no }}</td>
              <td><span class="status-pill" :class="row.status">{{ statusLabel(row.status) }}</span></td>
              <td>{{ row.viscosity_cp }}</td>
              <td>{{ row.wet_g }}</td>
              <td>{{ row.glaze_code }}</td>
              <td>{{ row.created_at && row.created_at.slice(0,19) }}</td>
            </tr>
            <tr v-if="expandedId === row.id" class="expanded-row">
              <td colspan="7">
                <div class="detail-panel" v-if="detail && detail.run">
                  <h3>批次明细 · {{ detail.run.run_no }}</h3>
                  <div class="detail-grid">
                    <div v-for="(v,k) in detail.run" :key="k"><strong>{{ k }}</strong>: {{ v }}</div>
                  </div>
                  <h3 style="margin-top:1rem">事件</h3>
                  <pre style="font-size:0.8rem;max-height:8rem;overflow:auto">{{ JSON.stringify(detail.events, null, 2) }}</pre>
                  <h3>色差样</h3>
                  <pre style="font-size:0.8rem">{{ JSON.stringify(detail.delta_samples, null, 2) }}</pre>
                  <h3>窑后合格章 · 影子扣留</h3>
                  <div v-if="detail.shadow_pending && detail.shadow_pending.length" style="margin-bottom:0.5rem">
                    <span class="shadow-tag" v-for="b in detail.shadow_pending" :key="b.id">
                      影子扣留 #{{ b.id }} · 未升正 · {{ b.payload_obj && b.payload_obj.sample_no }}
                    </span>
                    <p style="font-size:0.78rem;color:var(--warn);margin:0.25rem 0 0">
                      色差样未回，章台抽屉锁上；本批次不被假绿连坐，回样齐套后由色差质检服务原子升正。
                    </p>
                  </div>
                  <p v-if="detail.formal_stamp" class="formal-tag">
                    正式合格章已盖 · 车 {{ detail.formal_stamp.car_no }} · 釉号 {{ detail.formal_stamp.glaze_code }} · 持章 {{ detail.formal_stamp.lane_winner }}
                  </p>
                  <p v-else-if="!(detail.shadow_pending && detail.shadow_pending.length)"
                     style="font-size:0.8rem;color:var(--fg-dim)">合格章栏空白：印泥盒盖着，未盖任何章。</p>
                  <pre style="font-size:0.75rem">{{ JSON.stringify(detail.stamps, null, 2) }}</pre>
                  <h3>联检闸（只读）</h3>
                  <ul style="font-size:0.85rem;padding-left:1.2rem">
                    <li v-for="c in (detail.panel_checks || [])" :key="c.code" :style="{color: c.ok ? 'var(--accent)' : 'var(--danger)'}">
                      {{ c.message }}
                    </li>
                  </ul>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
    <p style="margin-top:0.75rem;font-size:0.8rem;color:var(--fg-dim)">状态汇总：{{ JSON.stringify(summary) }}</p>
  </section>
  `,
};
