import { useEffect, useRef, useState } from "react"
import { motion, useReducedMotion } from "framer-motion"
import { CheckCircle2, Download, Home, LoaderCircle, MessageSquare, Printer, Volume2, VolumeX } from "lucide-react"
import toast from "react-hot-toast"
import OrderFeedback from "./OrderFeedback"

// The paper feeds out in PRINT_STEPS line-feeds; the sound schedules one motor burst per step so both stay in sync.
const PRINT_SECONDS = 3.2
const PRINT_STEPS = 32

// Move during the first ~45% of each step, then pause, like a stepper motor advancing paper.
const feedEase = (progress) => {
  const position = Math.min(Math.max(progress, 0), 1) * PRINT_STEPS
  const step = Math.min(Math.floor(position), PRINT_STEPS - 1)
  const local = Math.min((position - step) * 2.2, 1)
  return (step + local * local * (3 - 2 * local)) / PRINT_STEPS
}

const receiptEdge = "polygon(0 0,100% 0,100% 99%,96% 100%,92% 99%,88% 100%,84% 99%,80% 100%,76% 99%,72% 100%,68% 99%,64% 100%,60% 99%,56% 100%,52% 99%,48% 100%,44% 99%,40% 100%,36% 99%,32% 100%,28% 99%,24% 100%,20% 99%,16% 100%,12% 99%,8% 100%,4% 99%,0 100%)"

const money = (value) => `Rs. ${Math.round(Number(value || 0)).toLocaleString("en-IN")}`
const printSide = (value) => value === "double" ? "Double Side" : value === "single" ? "Single Side" : "Print"

// --- Receipt sounds -------------------------------------------------------------------------------------
// The printer sound is built from Web Audio oscillators and filtered noise; the tear sound is rendered
// sample-by-sample into an AudioBuffer for finer control over its transients. No audio files needed.
const randomBetween = (min, max) => min + Math.random() * (max - min)

function createAudioContext() {
  const AudioContext = window.AudioContext || window.webkitAudioContext
  if (!AudioContext) return null
  try {
    const context = new AudioContext()
    if (context.state === "suspended") context.resume().catch(() => {})
    return context
  } catch {
    return null
  }
}

// A short damped sine: the "tick" of a stepper coil, a cutter blade or a paper fibre snapping.
function addTick(data, rate, time, { frequency, decay, amplitude }) {
  const start = Math.floor(time * rate)
  const length = Math.floor(decay * 6 * rate)
  const omega = (2 * Math.PI * frequency) / rate
  for (let index = 0; index < length; index += 1) {
    const position = start + index
    if (position < 0 || position >= data.length) continue
    data[position] += amplitude * Math.sin(omega * index) * Math.exp(-index / (decay * rate))
  }
}

// A burst of white noise with a fast attack and a squared fade-out; `cutoff` high-passes it for a brighter hiss.
function addNoise(data, rate, time, duration, amplitude, { cutoff = 0, attack = 0.002 } = {}) {
  const start = Math.floor(time * rate)
  const length = Math.floor(duration * rate)
  const attackSamples = Math.max(1, Math.floor(attack * rate))
  const smoothing = cutoff ? 1 - Math.exp((-2 * Math.PI * cutoff) / rate) : 0
  let low = 0
  for (let index = 0; index < length; index += 1) {
    const position = start + index
    if (position < 0 || position >= data.length) continue
    const white = Math.random() * 2 - 1
    low += smoothing * (white - low)
    const sample = cutoff ? white - low : white
    const envelope = Math.min(1, index / attackSamples) * (1 - index / length) ** 2
    data[position] += amplitude * sample * envelope
  }
}

function renderTearSound(data, rate) {
  const ripStart = 0.17
  const ripSeconds = 0.36
  const teeth = 14

  // Grip: the paper crinkles and creaks as it is pinched and pulled taut.
  for (let index = 0; index < 14; index += 1) {
    addNoise(data, rate, randomBetween(0, 0.15), randomBetween(0.006, 0.02), randomBetween(0.08, 0.2), { cutoff: randomBetween(1500, 3000) })
  }
  addNoise(data, rate, 0.05, 0.14, 0.05, { cutoff: 700, attack: 0.05 })

  // Rip: thousands of fibres snapping. Each grain is a tiny bright noise pop; the tear gets brighter and
  // louder as it runs across the sheet and fades as the last fibres let go.
  const grains = 1600
  for (let index = 0; index < grains; index += 1) {
    const progress = Math.random()
    const envelope = Math.sin(Math.PI * Math.min(1, progress * 1.04)) ** 0.6
    const snap = Math.random() < 0.06 ? 2.2 : 1
    addNoise(data, rate, ripStart + progress * ripSeconds, randomBetween(0.0006, 0.0035), envelope * randomBetween(0.05, 0.5) * snap, {
      cutoff: 1200 + progress * 3800,
      attack: 0.0002,
    })
  }

  // Serrated edge: one distinct tick for each tooth the paper is dragged over.
  for (let tooth = 0; tooth < teeth; tooth += 1) {
    const time = ripStart + ((tooth + 0.5) / teeth) * ripSeconds
    addTick(data, rate, time, { frequency: randomBetween(2200, 2900), decay: 0.004, amplitude: randomBetween(0.35, 0.6) })
    addNoise(data, rate, time, 0.012, 0.3, { cutoff: 2600, attack: 0.0004 })
  }

  // Release: a last snap, then the torn strip flutters and drops with a soft thump.
  addNoise(data, rate, ripStart + ripSeconds, 0.05, 0.6, { cutoff: 2800, attack: 0.0005 })
  addNoise(data, rate, 0.56, 0.16, 0.1, { cutoff: 700, attack: 0.02 })
  addTick(data, rate, 0.66, { frequency: 130, decay: 0.025, amplitude: 0.45 })
}

function renderBuffer(context, seconds, render) {
  const rate = context.sampleRate
  const buffer = context.createBuffer(1, Math.ceil(seconds * rate), rate)
  const data = buffer.getChannelData(0)
  render(data, rate)

  let peak = 0
  for (let index = 0; index < data.length; index += 1) peak = Math.max(peak, Math.abs(data[index]))
  // Normalise, then soft-saturate so the quiet body of the sound is not swamped by the loudest transient.
  if (peak > 0) {
    const knee = Math.tanh(2.5)
    for (let index = 0; index < data.length; index += 1) data[index] = (0.9 * Math.tanh((2.5 * data[index]) / peak)) / knee
  }
  return buffer
}

function playBuffer(context, buffer, volume) {
  const source = context.createBufferSource()
  const softener = context.createBiquadFilter()
  const master = context.createGain()
  source.buffer = buffer
  softener.type = "lowpass"
  softener.frequency.value = 9000
  master.gain.value = volume
  source.connect(softener).connect(master).connect(context.destination)

  const closeContext = () => {
    if (context.state !== "closed") context.close().catch(() => {})
  }
  source.addEventListener("ended", closeContext)
  source.start()

  return {
    master,
    stop() {
      try {
        source.stop()
      } catch {
        // Already stopped.
      }
      closeContext()
    },
  }
}

function playTearSound() {
  const context = createAudioContext()
  if (!context) return
  playBuffer(context, renderBuffer(context, 0.95, renderTearSound), 0.75)
}

// Synthesised thermal-printer sound: a motor whir, one noisy burst per line-feed, and a cutter snip at the end.
function startPrinterSound() {
  const context = createAudioContext()
  if (!context) return null

  const start = context.currentTime + 0.08
  const end = start + PRINT_SECONDS
  const master = context.createGain()
  master.connect(context.destination)

  const noiseBuffer = context.createBuffer(1, context.sampleRate, context.sampleRate)
  const noise = noiseBuffer.getChannelData(0)
  for (let index = 0; index < noise.length; index += 1) noise[index] = Math.random() * 2 - 1

  const burst = (time, { duration, frequency, q, gain, type = "bandpass" }) => {
    const source = context.createBufferSource()
    const filter = context.createBiquadFilter()
    const envelope = context.createGain()
    source.buffer = noiseBuffer
    filter.type = type
    filter.frequency.value = frequency
    filter.Q.value = q
    envelope.gain.setValueAtTime(0.0001, time)
    envelope.gain.exponentialRampToValueAtTime(gain, time + 0.006)
    envelope.gain.exponentialRampToValueAtTime(0.0001, time + duration)
    source.connect(filter).connect(envelope).connect(master)
    source.start(time, Math.random() * 0.7)
    source.stop(time + duration + 0.02)
  }

  const motor = context.createOscillator()
  const motorFilter = context.createBiquadFilter()
  const motorGain = context.createGain()
  motor.type = "sawtooth"
  motor.frequency.setValueAtTime(70, start)
  motor.frequency.linearRampToValueAtTime(92, start + 0.4)
  motor.frequency.linearRampToValueAtTime(64, end)
  motorFilter.type = "lowpass"
  motorFilter.frequency.value = 520
  motorGain.gain.setValueAtTime(0.0001, start)
  motorGain.gain.exponentialRampToValueAtTime(0.035, start + 0.12)
  motorGain.gain.setValueAtTime(0.035, end - 0.15)
  motorGain.gain.exponentialRampToValueAtTime(0.0001, end)
  motor.connect(motorFilter).connect(motorGain).connect(master)
  motor.start(start)
  motor.stop(end + 0.05)

  const stepSeconds = PRINT_SECONDS / PRINT_STEPS
  for (let step = 0; step < PRINT_STEPS; step += 1) {
    const time = start + step * stepSeconds
    burst(time, { duration: stepSeconds * 0.6, frequency: 2600 + Math.random() * 900, q: 0.9, gain: 0.11 })
    burst(time, { duration: 0.03, frequency: 900, q: 0.7, gain: 0.06 })
  }
  burst(end, { duration: 0.09, frequency: 3400, q: 0.6, gain: 0.2, type: "highpass" })
  burst(end, { duration: 0.05, frequency: 500, q: 0.8, gain: 0.12 })

  const closeContext = () => {
    if (context.state !== "closed") context.close().catch(() => {})
  }
  const closeTimer = window.setTimeout(closeContext, (PRINT_SECONDS + 0.8) * 1000)

  return {
    setMuted(muted) {
      master.gain.setTargetAtTime(muted ? 0 : 1, context.currentTime, 0.02)
    },
    stop() {
      window.clearTimeout(closeTimer)
      closeContext()
    },
  }
}

const pdfEscape = (value) => String(value || "").replace(/[\\()]/g, "\\$&").replace(/[^\x20-\x7E]/g, "")

function receiptPdf(order) {
  const lines = [
    "BATPRINT - PAYMENT RECEIPT",
    `Order #BP${order.id}`,
    "",
    "PAYMENT CONFIRMED",
    "Your online payment was confirmed by Cashfree.",
    "",
    "CUSTOMER",
    `Name: ${order.user_name || "Not provided"}`,
    `Phone: ${order.contact_number || order.phone_number || "Not provided"}`,
    `Alternate: ${order.alternate_contact_number || "Not provided"}`,
    "",
    "DELIVERY",
    `Type: ${order.delivery_type === "hostel" ? "Hostel" : "Day Scholar"}`,
    `Location: ${order.hostel_name || order.hostel || "Not provided"}`,
    "",
    "ORDER ITEMS",
    ...(order.items || []).flatMap((item) => [
      `${item.item_name || "Custom PDF"} | ${printSide(item.print_type)} | Qty ${item.quantity}`,
      money(item.total_price),
    ]),
    "",
    "PAYMENT",
    `Amount paid: ${money(order.total_amount || order.amount)}`,
    "Payment method: Online",
    `Payment reference: ${order.transaction_id || "Cashfree confirmed"}`,
    `Order date: ${new Date(order.created_at || Date.now()).toLocaleString()}`,
    "",
    "CANCELLATION POLICY",
    "Books are printed to your requirements. Once printing starts, cancellation or changes are not possible.",
    "",
    "Thank you for your order.",
  ].map(pdfEscape)

  const content = ["BT", "/F1 10 Tf", "50 790 Td"]
  lines.forEach((line, index) => {
    if (index) content.push("0 -14 Td")
    content.push(`(${line}) Tj`)
  })
  content.push("ET")
  const stream = content.join("\n")
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
  ]
  let pdf = "%PDF-1.4\n"
  const offsets = [0]
  objects.forEach((object, index) => {
    offsets.push(pdf.length)
    pdf += `${index + 1} 0 obj\n${object}\nendobj\n`
  })
  const xref = pdf.length
  pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`
  offsets.slice(1).forEach((offset) => { pdf += `${String(offset).padStart(10, "0")} 00000 n \n` })
  pdf += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`
  return new Blob([pdf], { type: "application/pdf" })
}

export default function PaymentReceipt({ order, onContinue, onShop }) {
  const reduceMotion = useReducedMotion()
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [printing, setPrinting] = useState(!reduceMotion)
  const [muted, setMuted] = useState(false)
  const [feedbackRequest, setFeedbackRequest] = useState(0)
  const [openedAt] = useState(() => Date.now())
  const soundRef = useRef(null)

  useEffect(() => {
    if (reduceMotion) return undefined
    const timer = window.setTimeout(() => setPrinting(false), PRINT_SECONDS * 1000 + 200)
    soundRef.current = startPrinterSound()
    return () => {
      window.clearTimeout(timer)
      soundRef.current?.stop()
      soundRef.current = null
    }
  }, [reduceMotion])

  useEffect(() => {
    soundRef.current?.setMuted(muted)
  }, [muted])

  const saveReceipt = () => {
    if (saving || printing) return
    setSaving(true)
    playTearSound()
    const download = () => {
      const url = URL.createObjectURL(receiptPdf(order))
      const link = document.createElement("a")
      link.href = url
      link.download = `BatPrint-Receipt-BP${order.id}.pdf`
      link.click()
      URL.revokeObjectURL(url)
      setSaving(false)
      setSaved(true)
      toast.success("Receipt saved")
    }
    if (reduceMotion) download()
    else window.setTimeout(download, 920)
  }

  if (saved) {
    return (
      <motion.section
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: reduceMotion ? 0 : 0.3, ease: "easeOut" }}
        className="mx-auto w-full max-w-xl py-10 text-center"
      >
        <div className="mx-auto grid h-16 w-16 place-items-center rounded-full border border-emerald-400/30 bg-emerald-400/10"><CheckCircle2 className="h-8 w-8 text-emerald-400" /></div>
        <h1 className="mt-5 text-2xl font-black text-white">Receipt Saved</h1>
        <p className="mx-auto mt-2 max-w-sm text-sm leading-6 text-white/55">Your receipt has been saved successfully. You can also find this order in My Orders.</p>
        <div className="mt-7 grid gap-3 sm:grid-cols-3">
          <button type="button" onClick={onContinue} className="flex min-h-12 items-center justify-center gap-2 rounded-xl bg-yellow-400 px-5 font-bold text-black transition hover:bg-yellow-300"><Home className="h-4 w-4" /> View My Orders</button>
          <button type="button" onClick={() => setFeedbackRequest((value) => value + 1)} className="flex min-h-12 items-center justify-center gap-2 rounded-xl border border-yellow-400/35 bg-yellow-400/10 px-5 font-semibold text-yellow-200 transition hover:bg-yellow-400/20"><MessageSquare className="h-4 w-4" /> Give Feedback</button>
          <button type="button" onClick={onShop} className="min-h-12 rounded-xl border border-white/10 bg-white/5 px-5 font-semibold text-white transition hover:bg-white/10">Continue Shopping</button>
        </div>
        <OrderFeedback orderId={order.id} openRequest={feedbackRequest} hideTrigger />
      </motion.section>
    )
  }

  return (
    <section className="mx-auto w-full max-w-xl pb-6" aria-live="polite">
      <motion.div
        initial={{ opacity: 0, y: 18 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: reduceMotion ? 0 : 0.34, ease: "easeOut" }}
        className="relative z-20 mx-1 rounded-[26px] border border-white/10 bg-[#292929] p-4 shadow-[0_28px_70px_rgba(0,0,0,0.48)] sm:mx-4 sm:p-5"
      >
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="grid h-10 w-10 place-items-center rounded-xl bg-yellow-400 text-black"><Printer className="h-5 w-5" /></div>
            <div><div className="flex items-center gap-2"><span className="grid h-9 w-9 shrink-0 place-items-center overflow-hidden rounded-lg bg-black/20"><img src="/bat-logo.png" alt="BatPrint" className="h-16 w-16 max-w-none scale-[2.2] object-contain" /></span><p className="text-sm font-black tracking-[0.16em] text-white">BATPRINT</p></div><p className="mt-0.5 text-xs text-white/45">Order BP{order.id}</p></div>
          </div>
          <div className="text-right"><p className="text-xs text-white/45">Amount</p><p className="text-lg font-black text-white">{money(order.total_amount || order.amount)}</p></div>
        </div>
        <div className="mt-5 rounded-2xl bg-[#141414] px-4 py-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]">
          <div className="flex items-center gap-3">
            {printing ? <LoaderCircle className="h-5 w-5 animate-spin text-yellow-300" /> : <CheckCircle2 className="h-5 w-5 text-emerald-400" />}
            <div><p className="font-semibold text-white">{printing ? "Printing your receipt" : "Order placed successfully"}</p><p className="mt-0.5 text-sm text-white/45">{printing ? "Please wait while your receipt is prepared" : "Paid"}</p></div>
            {printing && !reduceMotion && (
              <button type="button" onClick={() => setMuted((value) => !value)} aria-label={muted ? "Unmute printer sound" : "Mute printer sound"} aria-pressed={muted} className="ml-auto grid h-9 w-9 shrink-0 place-items-center rounded-lg text-white/60 transition hover:bg-white/10 hover:text-white">
                {muted ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
              </button>
            )}
          </div>
        </div>
        <div className="absolute inset-x-4 -bottom-2 flex h-4 sm:inset-x-7 items-center overflow-hidden rounded-full bg-black px-3 shadow-[inset_0_2px_5px_rgba(255,255,255,0.07),0_5px_8px_rgba(0,0,0,0.5)]">
          <motion.div aria-hidden="true" animate={printing ? { x: ["-35%", "135%"] } : { x: "135%" }} transition={{ duration: printing ? 0.72 : 0, repeat: printing ? Infinity : 0, ease: "linear" }} className="h-1 w-16 rounded-full bg-white/15" />
        </div>
      </motion.div>

      {/* Paper exits from under the printer slot: this wrapper clips the receipt so it only shows below the slot. */}
      <div className="relative z-10 mx-6 -mt-1 overflow-hidden pb-2 sm:mx-12">
        <div aria-hidden="true" className="pointer-events-none absolute inset-x-0 top-0 z-30 h-3 bg-gradient-to-b from-black/60 to-transparent" />
        <motion.div
          aria-hidden="true"
          animate={saving && !reduceMotion ? { opacity: [0, 1, 0], scaleX: [0.18, 1, 0.36], y: [0, 1, 6] } : { opacity: 0, scaleX: 0.18, y: 0 }}
          transition={{ duration: reduceMotion ? 0 : 0.82, times: [0, 0.28, 1], ease: "easeInOut" }}
          className="pointer-events-none absolute inset-x-7 top-[52%] z-20 h-px origin-center bg-yellow-200 shadow-[0_0_14px_rgba(253,224,71,0.9)]"
        />
      <motion.article
        animate={saving && !reduceMotion
          ? {
              y: ["0%", "-1%", "1.2%", "9.5%"],
              opacity: [1, 1, 0.96, 0],
              scale: [1, 1.008, 0.992, 0.975],
              rotate: [0, 0, 0.25, 0.8],
              clipPath: [receiptEdge, receiptEdge, "polygon(0 0,100% 0,100% 48%,96% 52%,92% 48%,88% 53%,84% 48%,80% 53%,76% 48%,72% 53%,68% 48%,64% 53%,60% 48%,56% 53%,52% 48%,48% 53%,44% 48%,40% 53%,36% 48%,32% 53%,28% 48%,24% 53%,20% 48%,16% 53%,12% 48%,8% 53%,4% 48%,0 52%)", "polygon(0 0,100% 0,100% 48%,96% 52%,92% 48%,88% 53%,84% 48%,80% 53%,76% 48%,72% 53%,68% 48%,64% 53%,60% 48%,56% 53%,52% 48%,48% 53%,44% 48%,40% 53%,36% 48%,32% 53%,28% 48%,24% 53%,20% 48%,16% 53%,12% 48%,8% 53%,4% 48%,0 52%)"],
            }
          : { y: "0%", opacity: 1, scale: 1, rotate: 0, clipPath: receiptEdge }}
        initial={{ opacity: 1, y: reduceMotion ? "0%" : "-100%", clipPath: receiptEdge }}
        transition={saving
          ? { duration: reduceMotion ? 0 : 0.86, times: [0, 0.2, 0.52, 1], ease: "easeInOut" }
          : { duration: reduceMotion ? 0 : PRINT_SECONDS, ease: feedEase }}
        className="relative z-10 overflow-hidden border border-black/15 bg-[#f8f6ef] text-zinc-900 shadow-[0_24px_80px_rgba(0,0,0,0.42)] [will-change:transform]"
      >
        <div className="border-b border-black/10 bg-[#202020] px-5 py-4 text-[#f8f6ef] sm:px-7">
          <div className="flex items-center gap-2"><span className="grid h-9 w-9 shrink-0 place-items-center overflow-hidden rounded-lg bg-black/20"><img src="/bat-logo.png" alt="BatPrint logo" className="h-16 w-16 max-w-none scale-[2.2] object-contain" /></span><p className="text-xs font-black uppercase tracking-[0.28em]">BatPrint</p></div>
          <div className="mt-2 flex items-end justify-between gap-3">
            <h1 className="text-2xl font-black">Payment Receipt</h1>
            <span className="text-sm font-bold">#BP{order.id}</span>
          </div>
        </div>

        <div className="space-y-6 px-5 py-6 sm:px-7">
          <div className="flex gap-3 rounded-xl border border-black/10 bg-black/[0.045] p-4 text-zinc-800">
            <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600" aria-hidden="true" />
            <div>
              <p className="font-bold">Payment confirmed</p>
              <p className="mt-1 text-sm leading-5 text-zinc-600">Your online payment was confirmed and your order was placed successfully.</p>
            </div>
          </div>

          <ReceiptSection title="Customer">
            <ReceiptRow label="Name" value={order.user_name || "Not provided"} />
            <ReceiptRow label="Contact" value={order.contact_number || order.phone_number || "Not provided"} />
            {order.alternate_contact_number && <ReceiptRow label="Alternate" value={order.alternate_contact_number} />}
          </ReceiptSection>

          <ReceiptSection title="Delivery">
            <ReceiptRow label="Type" value={order.delivery_type === "hostel" ? "Hostel" : "Day Scholar"} />
            <ReceiptRow label="Location" value={order.hostel_name || order.hostel || "Not provided"} />
          </ReceiptSection>

          <ReceiptSection title="Order">
            <div className="space-y-3">
              {(order.items || []).map((item) => (
                <div key={item.id} className="flex items-start justify-between gap-4 text-sm">
                  <div className="min-w-0"><p className="truncate font-semibold text-zinc-900">{item.item_name || "Custom PDF"}</p><p className="mt-1 text-zinc-500">{printSide(item.print_type)} · Qty: {item.quantity}</p></div>
                  <p className="shrink-0 font-bold text-zinc-900">{money(item.total_price)}</p>
                </div>
              ))}
            </div>
          </ReceiptSection>

          <ReceiptSection title="Payment">
            <ReceiptRow label="Amount Paid" value={money(order.total_amount || order.amount)} prominent />
            <ReceiptRow label="Payment Method" value="Online" />
            <ReceiptRow label="Payment Reference" value={order.transaction_id || "Cashfree confirmed"} />
            <ReceiptRow label="Order Date" value={new Date(order.created_at || openedAt).toLocaleString()} />
          </ReceiptSection>

          <ReceiptSection title="Cancellation policy">
            <p className="text-sm leading-6 text-zinc-600">Books are printed specifically to your requirements. Once printing starts, cancellation or changes are not possible.</p>
          </ReceiptSection>

          <p className="border-t border-dashed border-black/15 pt-5 text-center text-sm text-zinc-500">Thank you for your order.</p>
        </div>
      </motion.article>
      </div>

      <OrderFeedback orderId={order.id} openRequest={feedbackRequest} hideTrigger />

      <div className="mt-5 grid gap-3 sm:grid-cols-3">
        <button type="button" onClick={saveReceipt} disabled={saving || printing} className="flex min-h-12 items-center justify-center gap-2 rounded-xl bg-yellow-400 px-5 font-bold text-black transition hover:bg-yellow-300 disabled:opacity-70">
          {printing ? <LoaderCircle className="h-5 w-5 animate-spin" /> : saved ? <CheckCircle2 className="h-5 w-5" /> : <Download className="h-5 w-5" />} {printing ? "Printing receipt..." : saving ? "Tearing and saving..." : saved ? "Receipt saved" : "Save Receipt"}
        </button>
        <button type="button" onClick={() => setFeedbackRequest((value) => value + 1)} className="flex min-h-12 items-center justify-center gap-2 rounded-xl border border-yellow-400/35 bg-yellow-400/10 px-5 font-semibold text-yellow-200 transition hover:bg-yellow-400/20"><MessageSquare className="h-4 w-4" /> Give Feedback</button>
        <button type="button" onClick={onContinue} className="flex min-h-12 items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/5 px-5 font-semibold text-white transition hover:bg-white/10"><Home className="h-4 w-4" /> View My Orders</button>
      </div>
    </section>
  )
}

function ReceiptSection({ title, children }) {
  return <section><h2 className="mb-3 text-xs font-bold uppercase tracking-[0.2em] text-zinc-500">{title}</h2><div className="space-y-2">{children}</div></section>
}

function ReceiptRow({ label, value, prominent = false }) {
  return <div className="flex items-start justify-between gap-4 text-sm"><span className="text-zinc-500">{label}</span><span className={`max-w-[65%] break-words text-right ${prominent ? "text-lg font-black text-zinc-900" : "font-medium text-zinc-800"}`}>{value}</span></div>
}
