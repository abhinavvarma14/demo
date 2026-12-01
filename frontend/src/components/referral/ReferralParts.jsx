import { useState } from "react"
import { Check, Copy } from "lucide-react"

// Older browsers and some in-app browsers refuse the async clipboard API; this selection-based copy still works
// from a tap.
const legacyCopy = (value) => {
  const area = document.createElement("textarea")
  area.value = value
  area.setAttribute("readonly", "")
  area.style.position = "fixed"
  area.style.opacity = "0"
  document.body.appendChild(area)
  area.select()
  let copied = false
  try {
    copied = document.execCommand("copy")
  } catch {
    copied = false
  }
  document.body.removeChild(area)
  return copied
}

export function CopyButton({ text, label = "Copy", copiedLabel = "Copied", className = "" }) {
  const [result, setResult] = useState("")
  const copied = result === "copied"

  const copy = async () => {
    let ok = false
    try {
      await navigator.clipboard.writeText(String(text))
      ok = true
    } catch {
      ok = legacyCopy(String(text))
    }
    setResult(ok ? "copied" : "failed")
    window.setTimeout(() => setResult(""), 2000)
  }

  return (
    <button
      type="button"
      onClick={copy}
      className={`inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-semibold text-white transition hover:bg-white/10 ${className}`}
    >
      {copied ? <Check className="h-4 w-4 text-emerald-400" aria-hidden="true" /> : <Copy className="h-4 w-4" aria-hidden="true" />}
      {copied ? copiedLabel : result === "failed" ? "Copy failed" : label}
    </button>
  )
}

export function StatTile({ label, value, hint, highlight = false }) {
  return (
    <div
      className={`min-w-0 rounded-2xl border p-4 ${
        highlight ? "border-yellow-400/35 bg-yellow-400/10" : "border-white/10 bg-[#0d0d0d]"
      }`}
    >
      <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-white/45">{label}</p>
      <p className={`mt-1.5 break-words text-2xl font-black leading-tight ${highlight ? "text-yellow-300" : "text-white"}`}>{value}</p>
      {hint && <p className="mt-1 text-xs leading-snug text-white/40">{hint}</p>}
    </div>
  )
}

const STATUS_STYLES = {
  pending: "border-yellow-400/25 bg-yellow-400/10 text-yellow-300",
  eligible: "border-sky-400/25 bg-sky-400/10 text-sky-300",
  rewarded: "border-emerald-400/25 bg-emerald-400/10 text-emerald-300",
  rejected: "border-red-400/25 bg-red-400/10 text-red-300",
  reversed: "border-orange-400/25 bg-orange-400/10 text-orange-300",
}

export function StatusChip({ status, label }) {
  return (
    <span
      className={`inline-flex items-center whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-bold uppercase tracking-wide ${
        STATUS_STYLES[status] || "border-white/10 bg-white/5 text-white/60"
      }`}
    >
      {label || status}
    </span>
  )
}
