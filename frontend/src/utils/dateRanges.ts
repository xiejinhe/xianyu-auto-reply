/**
 * 演出日期串展开（前端展示用，与后端 common/services/date_ranges.py 规则一致）。
 * 范围符：~ ～ - － — 至 到；列举符：、 , ， / 空格。
 * 输出 key：YYYY.M.D / M.D / D；非法日期和时间/区号一律丢弃。
 * 纯函数，不联网、不写库。
 */

type MaybeDate = { y: number | null; mo: number | null; d: number }
type Token = {
  d: number
  end: number
  hasMonth?: boolean
  y?: number | null
  mo?: number | null
  invalid?: boolean
}
type Resolved = MaybeDate & { end: number }

const ANCHOR = /(?:(?<y>\d{4})\s*[年.\/\-]\s*)?(?<mo>\d{1,2})\s*[月.\/\-]\s*(?<d>\d{1,2})\s*[号日]?(?![\d排区段座行层张连])/y
const BARE_DAY = /(\d{1,2})\s*[号日]/y
const SLASH_LIST = /(\d{1,2}(?:\s*[\/、]\s*\d{1,2}){1,})\s*[号日](?!\d)/y
const RANGE_LINK = /[ \t]*[~～\-－—至到][ \t]*/y
const LIST_LINK = /[ \t]*[、,，\/][ \t]*|[ \t]+/y
const DOT_NEXT = /[ \t]*\.[ \t]*(\d{1,2})(?!\d)/y
const BARE_NUMBER = /(\d{1,2})(?!\d)/y
const SYNTHETIC_YEAR = 2000
const MAX_STEPS = 40000

const matchAt = (re: RegExp, src: string, pos: number): RegExpExecArray | null => {
  re.lastIndex = pos
  const m = re.exec(src)
  return m && m.index === pos ? m : null
}

function daysInMonth(y: number | null, mo: number): number {
  if (mo < 1 || mo > 12) return 0
  if (mo !== 2) return [0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo]
  if (y === null) return 29
  return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0 ? 29 : 28
}

function validDate(y: number | null, mo: number | null, d: number): boolean {
  if (d < 1 || d > 31) return false
  if (mo === null) return true
  return mo >= 1 && mo <= 12 && d <= daysInMonth(y, mo)
}

function keyOf(t: MaybeDate): string {
  if (t.y !== null) return `${t.y}.${t.mo}.${t.d}`
  if (t.mo !== null) return `${t.mo}.${t.d}`
  return String(t.d)
}

function tupleOf(t: MaybeDate): string {
  return `${t.y ?? ''}-${t.mo ?? ''}-${t.d}`
}

class Scanner {
  src: string
  records = new Map<string, string>()
  ctxY: number | null = null
  ctxMo: number | null = null
  last: MaybeDate | null = null

  constructor(src: string) {
    this.src = src
  }

  add(t: MaybeDate, keepYear = true) {
    const y = keepYear ? t.y : null
    const next = { y, mo: t.mo, d: t.d }
    if (validDate(y, t.mo, t.d) && !this.records.has(tupleOf(next))) {
      this.records.set(tupleOf(next), keyOf(next))
    }
  }

  remember(t: MaybeDate) {
    this.last = { y: t.y, mo: t.mo, d: t.d }
  }

  readAnchor(p: number): Token | null {
    const m = matchAt(ANCHOR, this.src, p)
    if (!m || !m.groups) return null
    const mo = Number(m.groups.mo)
    const d = Number(m.groups.d)
    const hasYear = Boolean(m.groups.y)
    let y = hasYear ? Number(m.groups.y) : this.ctxY
    if (!hasYear && this.ctxMo !== null && mo < this.ctxMo && y !== null) y += 1
    if (!validDate(y, mo, d)) return { d, end: m.index + m[0].length, invalid: true }
    return { d, end: m.index + m[0].length, y, mo, hasMonth: true }
  }

  readBareDay(p: number): Token | null {
    const m = matchAt(BARE_DAY, this.src, p)
    return m ? { d: Number(m[1]), end: m.index + m[0].length, hasMonth: false } : null
  }

  readBareNumber(p: number): Token | null {
    const m = matchAt(BARE_NUMBER, this.src, p)
    return m ? { d: Number(m[1]), end: m.index + m[0].length, hasMonth: false } : null
  }

  resolve(tok: Token): Resolved | null {
    const d = tok.d
    if (tok.hasMonth) {
      const y = tok.y ?? null
      const mo = tok.mo ?? null
      this.ctxY = y
      this.ctxMo = mo
      return { y, mo, d, end: tok.end }
    }
    const y = this.last ? this.last.y : this.ctxY
    const mo = this.last ? this.last.mo : this.ctxMo
    if (mo === null) return validDate(null, null, d) ? { y: null, mo: null, d, end: tok.end } : null
    const max = daysInMonth(y, mo)
    const day = max && d > max ? max : d
    return validDate(y, mo, day) ? { y, mo, d: day, end: tok.end } : null
  }

  addOne(t: Resolved) {
    this.add(t)
    this.remember(t)
  }

  addRange(from: MaybeDate, to: MaybeDate) {
    if (from.mo === null || to.mo === null) {
      this.add(to)
      this.remember(to)
      return
    }
    let ey = to.y ?? SYNTHETIC_YEAR
    const sy = from.y ?? SYNTHETIC_YEAR
    // 只有尾端确实排在起点之前才进位，避免 12-30~01-02 膨胀成 11 个月
    let guard = 0
    while (guard++ < 12 && (ey < sy || (ey === sy && (
      (to.mo as number) < (from.mo as number) ||
      ((to.mo as number) === (from.mo as number) && to.d < from.d)
    )))) {
      ey += 1
    }
    const lo = Math.round(Date.UTC(sy, from.mo - 1, from.d) / 86400000)
    const hi = Math.round(Date.UTC(ey, to.mo - 1, to.d) / 86400000)
    if (hi < lo) return
    const keepYear = from.y !== null || to.y !== null
    const limit = Math.min(hi, lo + MAX_STEPS)
    for (let n = lo; n <= limit; n += 1) {
      const dt = new Date(n * 86400000)
      this.add({
        y: keepYear ? dt.getUTCFullYear() : null,
        mo: dt.getUTCMonth() + 1,
        d: dt.getUTCDate(),
      })
    }
    this.remember(to)
  }

  parseOperand(p: number, kind: 'range' | 'list'): number | null {
    let tok = this.readAnchor(p)
    if (!tok) tok = this.readBareDay(p) || this.readBareNumber(p)
    if (!tok) return null
    if (tok.invalid) return tok.end
    const resolved = this.resolve(tok)
    if (!resolved) return tok.end
    if (kind === 'range' && this.last) this.addRange(this.last, resolved)
    else this.addOne(resolved)
    return resolved.end
  }

  consumeTail(start: number): number {
    let p = start
    for (let guard = 0; guard < 500; guard += 1) {
      const rest = this.src.slice(p)
      const range = matchAt(RANGE_LINK, rest, 0)
      if (range) {
        const end = this.parseOperand(p + range[0].length, 'range')
        if (end === null) break
        p = end
        continue
      }
      const list = matchAt(LIST_LINK, rest, 0)
      if (list) {
        const end = this.parseOperand(p + list[0].length, 'list')
        if (end === null) break
        p = end
        continue
      }
      const dot = matchAt(DOT_NEXT, rest, 0)
      if (dot && this.last && this.last.mo !== null) {
        const y = this.last.y
        const mo = this.last.mo
        const d = Math.min(Number(dot[1]), daysInMonth(y, mo) || 31)
        if (validDate(y, mo, d)) {
          this.addOne({ y, mo, d, end: 0 })
          p += dot[0].length
          continue
        }
      }
      break
    }
    return p
  }

  run(): string[] {
    let pos = 0
    while (pos < this.src.length) {
      const slash = matchAt(SLASH_LIST, this.src, pos)
      if (slash) {
        for (const part of slash[1].split(/[\/、]/)) {
          const day = Number(part.trim())
          if (Number.isInteger(day)) {
            const resolved = this.resolve({ d: day, end: 0, hasMonth: false })
            if (resolved) this.addOne(resolved)
          }
        }
        pos = slash.index + slash[0].length
        continue
      }
      const anchor = this.readAnchor(pos)
      if (anchor) {
        if (!anchor.invalid) {
          const resolved = this.resolve(anchor)
          if (resolved) {
            this.addOne(resolved)
            pos = this.consumeTail(resolved.end)
            continue
          }
        }
        pos = anchor.end
        continue
      }
      const bare = this.readBareDay(pos)
      if (bare) {
        const resolved = this.resolve(bare)
        if (resolved) {
          this.add(resolved)
          pos = this.consumeTail(resolved.end)
          continue
        }
      }
      pos += 1
    }
    return [...this.records.entries()]
      .sort(([a], [b]) => {
        const [ay, amo, ad] = a.split('-').map((x) => (x === '' ? -1 : Number(x)))
        const [by, bmo, bd] = b.split('-').map((x) => (x === '' ? -1 : Number(x)))
        return ay - by || amo - bmo || ad - bd
      })
      .map(([, key]) => key)
  }
}

/** 把日期串 / 日期串数组展开成规范化 key 列表（去重、排序、丢弃非法）。 */
export function expandDateRanges(value: unknown): string[] {
  const text = Array.isArray(value)
    ? value.map((x) => String(x ?? '').trim()).filter(Boolean).join('、')
    : String(value ?? '').trim()
  if (!text) return []
  if (/^\d{1,2}$/.test(text)) {
    const d = Number(text)
    return d >= 1 && d <= 31 ? [String(d)] : []
  }
  return new Scanner(text).run()
}
