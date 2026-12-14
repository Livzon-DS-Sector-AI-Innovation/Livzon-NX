type TemplateGroup = { title: string; fields: Record<string, string> }

// Each field uses its original worksheet column. Repeated labels are distinct
// when they appear in different worksheet groups.
export const FA_450_TEMPLATE = {
  summary: {
    label: "发酵汇总",
    groups: [
      {
        title: "种子罐",
        fields: {
          B: "进罐日期",
          C: "种子罐批",
          D: "菌号",
          E: "种子液PH",
          F: "种子液OD",
          G: "种子液残糖",
          H: "计料体积",
          I: "移种 周期",
          J: "移种OD",
          K: "移种 体积",
          L: "种子糖",
          M: "消前pH",
        },
      },
      {
        title: "发酵罐",
        fields: {
          N: "进罐日期",
          O: "发酵罐批",
          P: "计料体积",
          Q: "消前体积",
          R: "消后体积",
          S: "升温 周期",
          T: "升温OD",
          U: "溶氧回升周期",
          V: "最高 菌浓",
          W: "析晶 周期",
          X: "析晶糖体积",
          Y: "析晶用泡敌/s",
          Z: "整批共用泡敌/s",
          AA: "初糖",
          AB: "总耗糖 (正放)",
          AC: "空气累计流量",
          AD: "糖单耗",
          AE: "待放周期",
          AF: "待放体积",
          AG: "待放罐号",
          AH: "理论总体积",
        },
      },
      {
        title: "加热前体积",
        fields: {
          AI: "C",
          AJ: "D",
          AK: "E",
          AL: "随访罐/废液槽",
          AM: "合计",
        },
      },
      {
        title: "加热前后体积记录",
        fields: {
          AN: "正放体积",
          AO: "200T待放罐耗糖/kl",
          AP: "200T待放放罐体积/kl",
          AQ: "挥发量",
        },
      },
      {
        title: "加热后体积",
        fields: {
          AR: "C",
          AS: "D",
          AT: "E",
          AU: "随放罐/废液槽",
          AV: "合计",
        },
      },
      {
        title: "冷凝水与加热前产量",
        fields: {
          AW: "冷凝水",
          AX: "加热前 产量",
        },
      },
      {
        title: "加热后含量",
        fields: {
          AY: "C",
          AZ: "D",
          BA: "E",
          BB: "随放罐/废液槽",
        },
      },
      {
        title: "罐产与批号",
        fields: {
          BC: "实际罐产(kg)",
          BD: "ERP交接罐产",
          BE: "放罐批号",
          BF: "备注",
        },
      },
    ],
  },
  analysis: {
    label: "涨幅与含量",
    groups: [
      {
        title: "罐批信息",
        fields: {
          B: "罐批号",
          C: "进罐日期",
        },
      },
      {
        title: "各时点含量",
        fields: {
          D: "12h",
          E: "13h",
          F: "14h",
          G: "15h",
          H: "16H",
          I: "20h",
          J: "21h",
          K: "22h",
          L: "23h",
          M: "24h",
          N: "34h",
          O: "35h",
          P: "36h",
          Q: "37h",
          R: "45h",
          S: "46h",
          T: "47h",
          U: "48h",
          V: "57h",
          W: "58h",
          X: "59h",
          Y: "60h",
          Z: "加热前",
        },
      },
      {
        title: "放罐统计",
        fields: {
          AA: "C含量",
          AB: "C体积",
          AC: "C罐产",
          AD: "D含量",
          AE: "D体积",
          AF: "D罐产",
          AG: "E含量",
          AH: "E体积",
          AI: "E罐产",
          AJ: "待放罐/废液槽体积",
          AK: "待放罐/废液槽含量",
          AL: "待放罐/废液槽产量",
        },
      },
      {
        title: "批次统计",
        fields: {
          AM: "平均含量",
          AN: "总体积",
          AO: "单产",
          AP: "停糖周期",
          AQ: "放罐周期",
        },
      },
    ],
  },
  volume: {
    label: "流量计体积",
    groups: [
      {
        title: "流量计体积统计",
        fields: {
          A: "批号",
          B: "消前体积",
          C: "消后体积",
          D: "保压罐称",
          E: "试漏罐称",
          F: "校溶氧罐称",
          G: "移种后罐称",
          H: "放罐罐称",
          I: "待放放罐体积",
          J: "正放放罐体积",
          K: "罐产",
          L: "备注",
        },
      },
    ],
  },
  materials: {
    label: "进罐与小料",
    groups: [
      {
        title: "罐批",
        fields: {
          A: "罐批",
        },
      },
      {
        title: "基础料统计",
        fields: {
          B: "计料",
          C: "酪氨酸",
          D: "酵母膏",
          E: "硫酸铵",
          F: "胰蛋白胨",
          G: "备注",
        },
      },
      {
        title: "糖及糖小料统计",
        fields: {
          H: "消糖日期",
          I: "糖小料计料",
          J: "消糖体积",
          K: "酪氨酸/Kg",
          L: "氢二钾/Kg",
          M: "片碱/Kg",
          N: "消后浓度 阿贝折射仪",
          O: "并后浓度 阿贝折射仪/糖机",
          P: "备注",
        },
      },
    ],
  },
  handoff: {
    label: "产量交接",
    groups: [
      {
        title: "放罐信息",
        fields: {
          A: "放罐日期",
          B: "罐批",
        },
      },
      {
        title: "体积/KL",
        fields: {
          C: "C",
          D: "D",
          E: "E",
          F: "待放/废液槽",
        },
      },
      {
        title: "含量/KL",
        fields: {
          G: "C",
          H: "D",
          I: "E",
          J: "待放/废液槽",
        },
      },
      {
        title: "产量与备注",
        fields: {
          K: "产量/Kg",
          L: "备注",
        },
      },
    ],
  },
} as const satisfies Record<string, { label: string; groups: TemplateGroup[] }>

export type Fa450Sheet = keyof typeof FA_450_TEMPLATE
