/**
 * What the picture shows, and which point feeds each part of it.
 *
 * This is the only file in web/ that knows point names. An id that is missing
 * from contracts/points.yaml shows as "not connected" and starts working by
 * itself once the point is added there under the same name.
 */
export const UNIT = { temp: "°F", pct: "%" };

export const CRAHS = [
  { tag: "CRAH-1", zone: "A" },
  { tag: "CRAH-2", zone: "B" },
];

export const IDS = {
  chwSupply: "CH-1.CHWS_T",
  chwReturn: "CH-1.CHWR_T",
  chwSetpoint: "CH-1.CHWS_SP",
  chillerStatus: "CH-1.STS",
  chillerLoad: "CH-1.LOAD",
  chillerPower: "METERS.CH1_KW",
  pumpSpeed: "CHWP-1.SPD_FBK",
  pumpFlow: "CHWP-1.FLOW",
  pumpStatus: "CHWP-1.STS",
  pumpPower: "METERS.PUMP_KW",
  outdoor: "HALL.OAT",
};
/** The power meters name equipment without dashes: METERS.CRAH1_KW. */
export const fanPowerId = (tag) => `METERS.${tag.replace("-", "")}_KW`;
export const itLoadId = (zone) => `METERS.IT_${zone}_KW`;
export const crahId = (tag, point) => `${tag}.${point}`;
export const hallId = (zone, point) => `HALL.${zone}_${point}`;

const crahParts = Object.fromEntries(
  CRAHS.map(({ tag, zone }) => [
    tag,
    {
      title: tag,
      kind: `Computer room air handler, serves zone ${zone}`,
      does: "Pulls hot air from above the racks through a filter, cools it across a coil of chilled water, and pushes it under the floor.",
      control: "Two loops. The fan speeds up when the cold aisle is too warm. The water valve opens when the supply air is too warm. If one CRAH stops, its valve shuts and the other CRAH looks after both zones.",
      main: crahId(tag, "SAT"),
      mine: (id) => id.startsWith(tag + "."),
      extra: [
        fanPowerId(tag), "CTRL.CAT_SP", "CTRL.SAT_SP", "CTRL.SAFE",
        `CTRL.${tag.replace("-", "")}_SF_OUT`, `CTRL.${tag.replace("-", "")}_CHWV_OUT`,
      ],
    },
  ]),
);

/** The parts you can click. `mine` picks a part's points by id. */
export const PARTS = {
  ...crahParts,
  "ZONE-A": {
    title: "Zone A",
    kind: "Cold aisle, racks and hot aisle",
    does: "Servers pull cold air from the cold aisle and blow it out hot into the hot aisle. The cold aisle temperature is the one that matters to the servers.",
    control: "Nothing here is controlled directly. The CRAH fans react to the cold aisle temperature.",
    main: "HALL.A_CAT",
    mine: (id) => id.startsWith("HALL.A_"),
    extra: [itLoadId("A")],
  },
  "ZONE-B": {
    title: "Zone B",
    kind: "Cold aisle, racks and hot aisle",
    does: "The mirror image of zone A. Both zones share the space under the floor and above the racks, so each CRAH also helps the other zone a little.",
    control: "Nothing here is controlled directly. The CRAH fans react to the cold aisle temperature.",
    main: "HALL.B_CAT",
    mine: (id) => id.startsWith("HALL.B_"),
    extra: [itLoadId("B")],
  },
  "CH-1": {
    title: "Chiller",
    kind: "Air-cooled chiller, 150 tons",
    does: "A large refrigerator for water. It takes heat out of the returning water and rejects it to the outdoor air with the fans on top. It works harder on hot days.",
    control: "It runs while a CRAH wants chilled water, and holds the leaving water at a setpoint. It must never run without water flow, because the water inside could freeze and burst it. Minimum on and off times protect the compressor. If the optimizer is switched on, it moves the setpoint to save power.",
    main: IDS.chwSupply,
    mine: (id) => id.startsWith("CH-1."),
    extra: [IDS.chillerPower, IDS.outdoor, "CTRL.OPT_EN", "CTRL.OPT_ACTIVE"],
  },
  "CHWP-1": {
    title: "Chilled water pump",
    kind: "Moves water around the loop",
    does: "Pushes warm return water through the chiller and on to the CRAH coils. Its power follows the cube of its speed, so slowing down a little saves a lot.",
    control: "It follows demand. When the most open water valve is nearly wide open, the pump speeds up. When every valve is half shut, it slows down to save power.",
    main: IDS.pumpFlow,
    mine: (id) => id.startsWith("CHWP-1."),
    extra: [IDS.pumpPower, "CTRL.VALVE_SP"],
  },
};

/** The command points of a part: what the controller drives. */
export function partOutputs(id, info) {
  return info.filter((p) => p.device === id && p.bacnet_object?.includes("-output"));
}

/** The parts an alarm belongs to. Alarms about the meters, the controller or
 * the site server have none, and show only in the alarm bar and list. */
export function alarmParts(alarm) {
  if (PARTS[alarm.equipment]) return [alarm.equipment];
  if (alarm.equipment !== "HALL") return [];
  if (alarm.point === IDS.outdoor) return ["CH-1"]; // drawn beside the chiller
  const zone = alarm.rule.match(/^HALL\.([AB])_/)?.[1];
  return zone ? [`ZONE-${zone}`] : ["ZONE-A", "ZONE-B"];
}

/** A part's points that really exist: its own first, then related ones. */
export function partPoints(part, info) {
  return [
    ...info.filter((p) => part.mine(p.id)),
    ...info.filter((p) => part.extra?.includes(p.id)),
  ];
}
