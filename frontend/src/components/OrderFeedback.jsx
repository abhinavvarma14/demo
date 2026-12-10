import { useEffect, useState } from "react"
import { Star } from "lucide-react"
import API from "../api/api"
import toast from "react-hot-toast"
import { getApiErrorMessage } from "../utils/apiError"

const CATEGORIES = ["Product Quality", "Pricing", "Payment", "Delivery", "Website Experience", "Customer Support", "Other"]
const LABELS = ["", "Very Poor", "Poor", "Average", "Good", "Excellent"]

function OrderFeedback({ orderId = null, openRequest = 0, hideTrigger = false }) {
  const isOrderFeedback = Boolean(orderId)
  const [feedback, setFeedback] = useState(null)
  const [checked, setChecked] = useState(false)
  const [loadError, setLoadError] = useState("")
  const [open, setOpen] = useState(false)
  const [skipped, setSkipped] = useState(false)
  const [rating, setRating] = useState(0)
  const [category, setCategory] = useState("")
  const [comment, setComment] = useState("")
  const [saving, setSaving] = useState(false)
  const [justSubmitted, setJustSubmitted] = useState(false)

  useEffect(() => {
    let active = true
    setChecked(false)
    setLoadError("")
    if (!isOrderFeedback) {
      setChecked(true)
      return () => { active = false }
    }
    API.get(`/orders/${orderId}/feedback`, { cache: false })
      .then((response) => { if (active) setFeedback(response.data) })
      .catch((error) => {
        if (!active || error.response?.status === 404) return
        setLoadError(getApiErrorMessage(error, "Unable to check your feedback status."))
      })
      .finally(() => { if (active) setChecked(true) })
    return () => { active = false }
  }, [isOrderFeedback, orderId])

  useEffect(() => {
    if (openRequest) setOpen(true)
  }, [openRequest])

  const submit = async () => {
    if (!rating || saving) return
    try {
      setSaving(true)
      const response = await API.post(isOrderFeedback ? `/orders/${orderId}/feedback` : "/feedback", { rating, category: category || null, comment: comment || null })
      setFeedback(response.data)
      setJustSubmitted(true)
      setOpen(false)
      toast.success("Thank you for your feedback! Your suggestions help us improve BatPrint.")
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to submit feedback"))
    } finally { setSaving(false) }
  }

  if (!checked) return <div className="mt-4 text-sm text-white/45">Checking feedback availability...</div>
  if (loadError) return <div className="mt-4 rounded-xl border border-red-400/30 bg-red-400/10 p-3 text-sm text-red-200">{loadError}</div>
  if (skipped) return null
  if (feedback) return <div className="mt-4 rounded-xl border border-white/10 bg-white/[0.03] p-4 text-sm">{justSubmitted && <div className="mb-3 rounded-lg border border-green-400/30 bg-green-400/10 px-3 py-2 text-green-200"><p className="font-semibold">Thank you!</p><p className="mt-1 text-xs text-green-100/75">Your feedback has been submitted successfully.</p></div>}<p className="font-semibold text-white">Your Feedback</p><div className="mt-2 flex items-center gap-1 text-yellow-400">{[1, 2, 3, 4, 5].map((star) => <Star key={star} className="h-4 w-4" fill={star <= feedback.rating ? "currentColor" : "none"} />)}<span className="ml-2 text-xs text-white/60">{LABELS[feedback.rating]}</span></div>{feedback.category && <p className="mt-3 text-xs text-white/50">{feedback.category}</p>}{feedback.comment && <p className="mt-2 leading-relaxed text-white/70">{feedback.comment}</p>}</div>
  if (!open) {
    if (hideTrigger) return null
    return <div className="mt-4 rounded-xl border border-yellow-400/35 bg-yellow-400/[0.04] p-4"><p className="font-semibold text-white">How was your BatPrint experience?</p><p className="mt-1 text-xs leading-relaxed text-white/55">{isOrderFeedback ? "Your order has been submitted. Tell us about your ordering experience." : "Tell us how we can make BatPrint better."}</p><div className="mt-3 flex gap-2"><button type="button" onClick={() => setSkipped(true)} className="rounded-lg border border-white/15 px-4 py-2 text-sm text-white">Skip for Now</button><button type="button" onClick={() => setOpen(true)} className="rounded-lg bg-yellow-400 px-4 py-2 text-sm font-semibold text-black">Give Feedback</button></div></div>
  }
  return <div className="mt-4 rounded-xl border border-yellow-400/35 bg-black/30 p-4"><p className="font-semibold text-white">How was your BatPrint experience?</p><p className="mt-1 text-xs text-white/55">{isOrderFeedback ? "Rate your ordering experience and optionally share more details." : "Your feedback helps us improve BatPrint."}</p><div className="mt-3 flex gap-2" role="radiogroup" aria-label="Star rating">{[1, 2, 3, 4, 5].map((star) => <button type="button" key={star} role="radio" aria-checked={rating === star} aria-label={`${star} star${star === 1 ? "" : "s"}`} onClick={() => setRating(star)} className="rounded p-1 text-yellow-400 transition hover:bg-yellow-400/10"><Star className="h-8 w-8" fill={star <= rating ? "currentColor" : "none"} /></button>)}</div>{rating > 0 && <p className="mt-1 text-xs text-white/60">{LABELS[rating]}</p>}<label className="mt-4 block text-xs text-white/60">Feedback Category (optional)<select value={category} onChange={(event) => setCategory(event.target.value)} style={{ colorScheme: "dark" }} className="mt-1 w-full rounded-lg border border-white/10 bg-[#171717] p-2 text-white"><option className="bg-[#171717] text-white" value="">Select a category</option>{CATEGORIES.map((item) => <option className="bg-[#171717] text-white" key={item} value={item}>{item}</option>)}</select></label><label className="mt-3 block text-xs text-white/60">What could we improve? (optional)<textarea value={comment} maxLength={500} onChange={(event) => setComment(event.target.value)} placeholder="Share your suggestions, issues, or ideas to help us improve BatPrint..." className="mt-1 w-full rounded-lg border border-white/10 bg-white/5 p-2 text-white" rows={3} /></label><div className="mt-3 flex gap-2"><button type="button" onClick={() => setSkipped(true)} className="rounded-lg border border-white/15 px-3 py-2 text-sm text-white">Skip for Now</button><button type="button" disabled={!rating || saving} onClick={submit} className="rounded-lg bg-yellow-400 px-3 py-2 text-sm font-semibold text-black disabled:opacity-50">{saving ? "Submitting..." : "Submit Feedback"}</button></div></div>
}

export default OrderFeedback
