export const WEATHER_PREFIX = "広島市｜週間天気";
export const JMA_FORECAST_URL = "https://www.jma.go.jp/bosai/forecast/data/forecast/340000.json";
const JMA_PAGE = "https://www.jma.go.jp/bosai/forecast/#area_type=offices&area_code=340000";
const WEATHER_AREA = "340010"; // 広島県南部
const WEEKLY_FALLBACK_AREA = "340000"; // 気象庁の週間予報区域の対応表にある広島県
const TEMPERATURE_POINT = "67437"; // 広島
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const JST = 9 * HOUR;
const WEEKDAYS = "日月火水木金土";

// 週間予報には天気の文章がないため、気象庁のコードを短い日本語表記に変換する。
// コードの追加時は気象庁の予報ページで照合し、推定で分類しない。
const LABELS: Readonly<Record<string, string>> = {
  100: "晴れ", 101: "晴れ時々曇り", 102: "晴れ一時雨", 103: "晴れ時々雨",
  104: "晴れ一時雪", 105: "晴れ時々雪", 106: "晴れ一時雨か雪", 107: "晴れ時々雨か雪", 108: "晴れ一時雨か雷雨",
  110: "晴れのち時々曇り", 111: "晴れのち曇り", 112: "晴れのち一時雨", 113: "晴れのち時々雨",
  114: "晴れのち雨", 115: "晴れのち一時雪", 116: "晴れのち時々雪", 117: "晴れのち雪",
  118: "晴れのち雨か雪", 119: "晴れのち雨か雷雨", 120: "晴れ、朝と夕方は一時雨",
  121: "晴れ、朝は一時雨", 122: "晴れ、夕方は一時雨", 123: "晴れ、山沿いで雷雨", 124: "晴れ、山沿いで雪",
  125: "晴れ、午後は雷雨", 126: "晴れ、昼頃から雨", 127: "晴れ、夕方から雨", 128: "晴れ、夜は雨",
  130: "朝は霧のち晴れ", 131: "晴れ、明け方は霧", 132: "晴れ、朝と夕方は曇り",
  140: "晴れ時々雷雨", 160: "晴れ一時雪か雨", 170: "晴れ時々雪か雨",
  181: "晴れのち雪か雨",
  200: "曇り", 201: "曇り時々晴れ", 202: "曇り一時雨", 203: "曇り時々雨",
  204: "曇り一時雪", 205: "曇り時々雪", 206: "曇り一時雨か雪", 207: "曇り時々雨か雪",
  208: "曇り一時雨か雷雨", 209: "霧", 210: "曇りのち時々晴れ", 211: "曇りのち晴れ", 212: "曇りのち一時雨",
  213: "曇りのち時々雨", 214: "曇りのち雨", 215: "曇りのち一時雪", 216: "曇りのち時々雪",
  217: "曇りのち雪", 218: "曇りのち雨か雪", 219: "曇りのち雨か雷雨", 220: "曇り、朝と夕方は一時雨",
  221: "曇り、朝は一時雨", 222: "曇り、夕方は一時雨", 223: "曇り、日中は時々晴れ",
  224: "曇り、昼頃から雨", 225: "曇り、夕方から雨", 226: "曇り、夜は雨",
  228: "曇り、昼頃から雪", 229: "曇り、夕方から雪", 230: "曇り、夜は雪", 231: "曇り、海上や海岸は霧か霧雨",
  240: "曇り時々雷雨", 250: "曇り時々雪で雷を伴う",
  260: "曇り一時雪か雨", 270: "曇り時々雪か雨", 281: "曇りのち雪か雨",
  300: "雨", 301: "雨時々晴れ", 302: "雨時々止む", 303: "雨時々雪", 304: "雨か雪",
  306: "大雨", 308: "雨と暴風", 309: "雨一時雪", 311: "雨のち晴れ", 313: "雨のち曇り",
  314: "雨のち時々雪", 315: "雨のち雪", 316: "雨か雪のち晴れ", 317: "雨か雪のち曇り",
  320: "朝は雨のち晴れ", 321: "朝は雨のち曇り", 322: "雨、朝と夜は一時雪", 323: "雨、昼頃から晴れ",
  324: "雨、夕方から晴れ", 325: "雨、夜は晴れ", 326: "雨、夕方から雪", 327: "雨、夜は雪",
  328: "雨、一時強い雨", 329: "雨、一時みぞれ", 340: "雪か雨", 350: "雷雨", 361: "雪か雨のち晴れ", 371: "雪か雨のち曇り",
  400: "雪", 401: "雪時々晴れ", 402: "雪時々止む", 403: "雪時々雨", 405: "大雪",
  406: "強い風雪", 407: "暴風雪", 409: "雪一時雨", 411: "雪のち晴れ", 413: "雪のち曇り",
  414: "雪のち雨", 420: "朝は雪のち晴れ", 421: "朝は雪のち曇り", 422: "雪、昼頃から雨", 423: "雪、夕方から雨",
  425: "雪、一時強い雪", 426: "雪のちみぞれ", 427: "雪、一時みぞれ", 450: "雪と雷",
};

type Fields = Record<string, unknown>;
type Reading = { hour: number; area: Fields; index: number };
type Forecast = { title: string; body: string };
const record = (value: unknown): Fields | undefined =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? value as Fields : undefined;
const valueAt = (reading: Reading | undefined, field: string): unknown => {
  const values = reading?.area[field];
  return reading && Array.isArray(values) ? values[reading.index] : undefined;
};

function jmaTime(value: unknown): number {
  if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+09:00$/.test(value)) {
    throw new Error("invalid_timestamp");
  }
  const time = Date.parse(value);
  if (!Number.isFinite(time) || new Date(time + JST).toISOString().slice(0, 19) !== value.slice(0, 19)) {
    throw new Error("invalid_timestamp");
  }
  return time;
}

function readings(series: Fields[], code: string, ...fields: string[]): ReadingGroups {
  const entries: ReadingGroups = new Map();
  for (const item of series) {
    if (!Array.isArray(item.areas) || !Array.isArray(item.timeDefines)) throw new Error("invalid_series");
    const area = item.areas.map(record).find(candidate => record(candidate?.area)?.code === code);
    if (!area || !fields.some(field => field in area)) continue;
    for (const [index, time] of item.timeDefines.entries()) {
      const local = jmaTime(time) + JST;
      const day = Math.floor(local / DAY) * DAY;
      const hour = (local - day) / HOUR;
      const group = entries.get(day) ?? [];
      if (group.some(entry => entry.hour === hour)) throw new Error("duplicate_forecast_time");
      group.push({ hour, area, index });
      entries.set(day, group);
    }
  }
  return entries;
}
type ReadingGroups = Map<number, Reading[]>;

function report(input: unknown, checkedAt: number, maxAge: number) {
  const data = record(input);
  if (!data || !Array.isArray(data.timeSeries)) throw new Error("invalid_report");
  const issuedAt = jmaTime(data.reportDatetime);
  if (issuedAt > checkedAt || checkedAt - issuedAt > maxAge) throw new Error("stale_or_future_report");
  const series = data.timeSeries.map(record);
  if (series.some(entry => !entry)) throw new Error("invalid_series");
  return { series: series as Fields[], localIssued: issuedAt + JST };
}

function integer(value: unknown, min: number, max: number): number | undefined {
  if (typeof value !== "string" || !/^-?\d{1,3}$/.test(value)) return undefined;
  const number = Number(value);
  return number >= min && number <= max ? number : undefined;
}

function shortPop(group: Reading[] | undefined, day: number, issued: number): number | undefined {
  if (!group) return undefined;
  const firstHour = day === Math.floor(issued / DAY) * DAY ? Math.ceil((issued - day) / (6 * HOUR)) * 6 : 0;
  let max: number | undefined;
  // 途中の時間帯が欠けている場合、その日の最大値は確定できない。
  for (let hour = firstHour; hour <= 18; hour += 6) {
    const pop = integer(valueAt(group.find(entry => entry.hour === hour), "pops"), 0, 100);
    if (pop === undefined) return undefined;
    max = Math.max(max ?? 0, pop);
  }
  return max;
}

function weather(short: Reading | undefined, weekly: Reading | undefined) {
  const raw = valueAt(short, "weathers");
  const shortCode = valueAt(short, "weatherCodes");
  const weekCode = valueAt(weekly, "weatherCodes");
  const description = typeof raw === "string" && raw.length <= 100 &&
    /^[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana} 　、。・ー]+$/u.test(raw) &&
    /晴|曇|くもり|雨|雪|雷|霧|みぞれ|あられ|ひょう/.test(raw)
    ? raw.trim().replace(/[ 　]+/g, " ").replace(/くもり/g, "曇り") : undefined;
  const shortLabel = typeof shortCode === "string" && /^\d{3}$/.test(shortCode) ? LABELS[shortCode] : undefined;
  const weekLabel = typeof weekCode === "string" && /^\d{3}$/.test(weekCode) ? LABELS[weekCode] : undefined;
  const text = description ?? shortLabel ?? weekLabel;
  const code = description || shortLabel ? shortCode : weekCode;
  // 記号はコードの先頭が示す天気を表す。変化や時間帯は日本語の表記で補う。
  const category = typeof code === "string" && /^[1-4]\d\d$/.test(code) && text ? Number(code[0]) : 0;
  return { text, mark: ["?", "☀", "☁", "☂", "❄"][category] };
}

export function renderHiroshimaForecast(input: unknown, checkedAt: number): Forecast {
  if (!Array.isArray(input) || input.length !== 2) throw new Error("invalid_reports");
  const short = report(input[0], checkedAt, 24 * HOUR);
  const week = report(input[1], checkedAt, 36 * HOUR);
  const shortWeather = readings(short.series, WEATHER_AREA, "weatherCodes", "weathers");
  const shortPops = readings(short.series, WEATHER_AREA, "pops");
  const shortTemps = readings(short.series, TEMPERATURE_POINT, "temps");
  const southWeek = readings(week.series, WEATHER_AREA, "weatherCodes", "pops");
  const usePrefecture = southWeek.size === 0;
  const weekWeather = usePrefecture ? readings(week.series, WEEKLY_FALLBACK_AREA, "weatherCodes", "pops") : southWeek;
  const weekTemps = readings(week.series, TEMPERATURE_POINT, "tempsMax", "tempsMin");
  const today = Math.floor((checkedAt + JST) / DAY) * DAY;
  const issuedDay = Math.floor(short.localIssued / DAY) * DAY;
  const rows = [];
  let confirmedDays = 0;
  for (let i = 0; i < 7; i++) {
    const day = today + i * DAY;
    const daily = new Date(day);
    const nearWeather = shortWeather.get(day)?.[0];
    const farWeather = weekWeather.get(day)?.find(entry => entry.hour === 0);
    const farTemp = weekTemps.get(day)?.find(entry => entry.hour === 0);
    const nearTemps = shortTemps.get(day);
    const nearHigh = nearTemps?.find(entry => entry.hour === 9);
    // 5時・11時発表の発表日0時欄は最高気温の複製が入るため、最低気温に使わない。
    const nearLow = day > issuedDay ? nearTemps?.find(entry => entry.hour === 0) : undefined;
    let high = integer(valueAt(nearHigh, "temps"), -60, 60) ?? integer(valueAt(farTemp, "tempsMax"), -60, 60);
    let low = integer(valueAt(nearLow, "temps"), -60, 60) ?? integer(valueAt(farTemp, "tempsMin"), -60, 60);
    if (high !== undefined && low !== undefined && high < low) high = low = undefined;
    const pop = shortPop(shortPops.get(day), day, short.localIssued) ?? integer(valueAt(farWeather, "pops"), 0, 100);
    const { mark, text } = weather(nearWeather, farWeather);
    if (text) confirmedDays++;
    const date = daily.toISOString().slice(5, 10).replace("-", "/");
    const temp = (value: number | undefined) => value === undefined ? "不明" : String(value).padStart(4);
    const rain = pop === undefined ? "不明" : `${pop}%`.padStart(4);
    rows.push(`${date}(${WEEKDAYS[daily.getUTCDay()]})  ${mark}  ${temp(high)}/${temp(low)}℃  | ${rain} | ${text ?? "不明"}`);
  }
  // 欠損は日ごとに表示する。過半数の天気が確認できない取得結果では既存付箋を保護する。
  if (confirmedDays < 4) throw new Error("insufficient_weather_coverage");
  const start = new Date(today).toISOString().slice(0, 10).replace(/-/g, "/");
  const end = new Date(today + 6 * DAY).toISOString().slice(0, 10).replace(/-/g, "/");
  const checked = new Date(checkedAt + JST).toISOString().slice(0, 16).replace("T", " ");
  const areaNote = usePrefecture && weekWeather.size ? "広島県南部（一部は広島県）" : "広島県南部";
  return {
    title: `${WEATHER_PREFIX} ${start}〜${end}`,
    body: ["気温：最高/最低　降水：降水確率", "", ...rows, "",
      `注意：天気・降水は${areaNote}、気温は広島地点の予報です。短期の降水確率は対象時間帯の最大値です。`,
      "予報は変わることがあります。最新の注意報・警報は気象庁でご確認ください。",
      `出典：気象庁（MemoChaで表示用に集約） ${JMA_PAGE}`, `最終確認日時：${checked} JST`].join("\n"),
  };
}
