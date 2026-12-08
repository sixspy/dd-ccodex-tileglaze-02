const CarsView = {
  props: ["api"],
  data() { return { items: [], err: "" }; },
  async mounted() {
    try {
      const r = await this.api("/api/mes/cars");
      this.items = r.items || [];
    } catch (e) { this.err = String(e.message || e); }
  },
  methods: {
    lampText(lamp) {
      if (!lamp) return "—";
      if (lamp.lamp === "green") return "绿灯·已盖窑后合格";
      if (lamp.lamp === "amber") return "黄灯·色差样未回（抽屉锁上）";
      return "灰灯·印泥盒盖着";
    },
  },
  template: `
  <section class="mes-table-wrap">
    <table class="mes-data">
      <thead><tr>
        <th>窑车号</th><th>已清扫</th><th>窑压正常</th><th>装车态</th>
        <th>窑尾章台灯</th><th>章面釉号</th><th>骑缝批次</th><th>备注</th>
      </tr></thead>
      <tbody>
        <tr v-for="c in items" :key="c.car_no">
          <td>{{ c.car_no }}</td>
          <td>{{ c.cleaned ? "是" : "否" }}</td>
          <td>{{ c.pressure_ok ? "是" : "否" }}</td>
          <td>{{ c.load_status }}</td>
          <td>
            <span class="lamp-dot" :class="c.stamp_lamp && c.stamp_lamp.lamp"></span>
            {{ lampText(c.stamp_lamp) }}
          </td>
          <td>{{ (c.stamp_lamp && c.stamp_lamp.glaze_code) || "—" }}</td>
          <td>{{ (c.stamp_lamp && c.stamp_lamp.run_no) || "—" }}</td>
          <td>{{ c.sweep_note }}</td>
        </tr>
      </tbody>
    </table>
    <p class="err" v-if="err">{{ err }}</p>
    <p class="lamp-legend">灯语：绿=正式合格章已盖；黄=色差样未回、影子扣留中（禁假绿）；灰=无章，抽屉锁着。</p>
  </section>
  `,
};
