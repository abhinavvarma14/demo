import { useEffect, useMemo, useRef, useState } from "react"
import { ArrowLeft, CreditCard, MessageCircle, ShieldCheck } from "lucide-react"
import { useNavigate, useSearchParams } from "react-router-dom"
import toast from "react-hot-toast"
import API, { createIdempotencyKey } from "../api/api"
import LoadingButton from "../components/LoadingButton"
import PaymentReceipt from "../components/PaymentReceipt"
import { getApiErrorMessage } from "../utils/apiError"

const hostels = ["Himalaya", "Lotus", "Tulip", "Aravali", "Vindhya", "Kailash", "Outside Hostel"]
const scriptUrl = "https://sdk.cashfree.com/js/v3/cashfree.js"

let cashfreeLoader

const loadCashfree = () => {
  if (window.Cashfree) return Promise.resolve(window.Cashfree)
  if (cashfreeLoader) return cashfreeLoader
  cashfreeLoader = new Promise((resolve, reject) => {
    const existing = document.querySelector(`script[src="${scriptUrl}"]`)
    const script = existing || document.createElement("script")
    const ready = () => window.Cashfree ? resolve(window.Cashfree) : reject(new Error("Cashfree did not load"))
    script.addEventListener("load", ready, { once: true })
    script.addEventListener("error", () => reject(new Error("Cashfree could not load")), { once: true })
    if (!existing) {
      script.src = scriptUrl
      script.async = true
      document.head.appendChild(script)
    }
  }).catch((error) => {
    cashfreeLoader = undefined
    throw error
  })
  return cashfreeLoader
}

function Checkout() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [cart, setCart] = useState(null)
  const [contactNumber, setContactNumber] = useState("")
  const [step, setStep] = useState("details")
  const [method, setMethod] = useState("online")
  const [loading, setLoading] = useState(false)
  const [receipt, setReceipt] = useState(null)
  const [codReady, setCodReady] = useState(false)
  const paymentIdempotencyKey = useRef(null)
  const returnHandled = useRef(false)
  const [form, setForm] = useState({ user_name: "", college_id: "", contact_number: "", alternate_contact_number: "", delivery_type: "hostel", hostel_name: "" })
  const returnedGatewayOrderId = params.get("cashfree_order_id")

  useEffect(() => {
    Promise.all([API.get("/cart", { cache: false }), API.get("/contact-settings", { cache: false })])
      .then(([cartResponse, contactResponse]) => {
        setContactNumber(String(contactResponse.data?.phone_number || "").replace(/\D/g, ""))
        // Cashfree confirms an order by clearing its cart. Do not let the normal
        // empty-cart guard unmount the payment-return receipt while it verifies.
        if (!cartResponse.data?.items?.length) {
          if (!returnedGatewayOrderId) {
            toast.error("Your cart is empty")
            navigate("/cart", { replace: true })
          }
          return
        }
        setCart(cartResponse.data)
      })
      .catch((error) => toast.error(getApiErrorMessage(error, "Unable to load checkout")))
  }, [navigate, returnedGatewayOrderId])

  const update = (key, value) => setForm((current) => ({ ...current, [key]: key.includes("number") ? value.replace(/\D/g, "").slice(0, 10) : value }))
  const valid = form.user_name.trim() && form.college_id.trim() && /^\d{10}$/.test(form.contact_number) && (form.delivery_type !== "hostel" || form.hostel_name)
  const total = Number(cart?.total_amount || 0)
  const coupon = Number(cart?.coupon_discount || 0)
  const delivery = Number(cart?.delivery_upgrade_total || 0)

  const codMessage = useMemo(() => {
    const books = (cart?.items || []).map((item) => `\n${item.item_name}\nQuantity: ${item.quantity}\nPrinting: ${item.mode === "color" ? "Colour" : "Black & White"}\nSides: ${item.print_type === "double" ? "Double" : "Single"}\nDelivery Speed: ${(item.delivery_speed || "standard").replace(/^./, (letter) => letter.toUpperCase())}`).join("\n")
    return `Hello BatPrint Team!\n\nI would like to request a Cash on Delivery order.\n\nName: ${form.user_name}\nStudent ID: ${form.college_id}\nMobile: ${form.contact_number}\nAlternate Mobile: ${form.alternate_contact_number || "Not provided"}\n${form.delivery_type === "hostel" ? `Hostel: ${form.hostel_name}\n` : "Day Scholar\n"}\nBOOK DETAILS\n${books}\n\nAmount to be paid: ₹${Math.round(total)}\n\nPAYMENT METHOD: CASH ON DELIVERY\n\nI confirm that the details are correct and understand the printing cancellation policy.\n\nPlease confirm my request.`
  }, [cart, coupon, delivery, form, total])

  useEffect(() => {
    if (!returnedGatewayOrderId || returnHandled.current) return
    returnHandled.current = true
    let active = true
    setLoading(true)
    API.post(`/payment/cashfree/verify/${encodeURIComponent(returnedGatewayOrderId)}`)
      .then((response) => {
        if (!active) return
        if (response.data.status === "PAID" && response.data.order) {
          window.history.replaceState({}, "", window.location.pathname)
          toast.success("Payment successful")
          setReceipt(response.data.order)
          return
        }
        toast.error(response.data.message || "Payment was not completed.")
        navigate("/orders", { replace: true })
      })
      .catch((error) => {
        if (!active) return
        toast.error(getApiErrorMessage(error, "Unable to confirm payment"))
        navigate("/orders", { replace: true })
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [navigate, returnedGatewayOrderId]) // Cashfree return is never treated as proof without this server check.

  useEffect(() => {
    if (step === "payment") loadCashfree().catch(() => {})
  }, [step])

  const startOnlinePayment = async () => {
    if (!valid) return toast.error("Please complete all delivery details")
    setLoading(true)
    try {
      paymentIdempotencyKey.current ||= createIdempotencyKey("cashfree")
      const response = await API.post("/payment/cashfree/session", form, { headers: { "Idempotency-Key": paymentIdempotencyKey.current } })
      if (response.data.status === "PAID") { toast.success("Payment successful"); navigate("/orders", { replace: true }); return }
      const Cashfree = await loadCashfree()
      const cashfree = Cashfree({ mode: response.data.environment === "sandbox" ? "sandbox" : "production" })
      await Promise.resolve(cashfree.checkout({ paymentSessionId: response.data.payment_session_id, redirectTarget: "_self" }))
      // Keep the button locked while Cashfree opens. The page normally redirects;
      // this fallback re-enables it only if the provider cannot take over.
      window.setTimeout(() => setLoading(false), 6000)
    } catch (error) { toast.error(getApiErrorMessage(error, "Unable to start payment")); setLoading(false) }
  }

  const continueCod = async () => {
    if (!valid || !codReady) return
    if (!contactNumber) return toast.error("The service contact number is temporarily unavailable.")
    const link = `https://wa.me/${contactNumber}?text=${encodeURIComponent(codMessage)}`
    window.location.assign(link)
  }

  if (receipt) return <div className="px-4 pb-28 pt-24"><PaymentReceipt order={receipt} onContinue={() => navigate("/orders")} onShop={() => navigate("/")} /></div>
  if (!cart) return <div className="min-h-screen px-4 pt-24 text-center text-white/50">Loading secure checkout…</div>

  return <div className="px-4 pb-28 pt-24"><div className="mx-auto max-w-2xl">
    <button onClick={() => navigate("/cart")} className="mb-5 inline-flex items-center gap-2 text-sm text-white/65"><ArrowLeft className="h-4 w-4" />Back to cart</button>
    <header className="mb-6"><p className="text-xs font-bold uppercase tracking-[.25em] text-yellow-300">BatPrint secure checkout</p><h1 className="mt-2 text-3xl font-black text-white">{step === "details" ? "Delivery details" : "Choose payment"}</h1></header>
    {step === "details" && <section className="premium-card rounded-2xl border border-white/10 bg-white/[.03] p-5"><div className="grid gap-4 md:grid-cols-2">
      <Field label="Full name"><input value={form.user_name} onChange={(e) => update("user_name", e.target.value)} /></Field><Field label="Mobile number"><input inputMode="numeric" value={form.contact_number} onChange={(e) => update("contact_number", e.target.value)} /></Field>
      <Field label="Student ID"><input value={form.college_id} onChange={(e) => update("college_id", e.target.value)} placeholder="Enter your ID number" /></Field><Field label="Alternate mobile (optional)"><input inputMode="numeric" value={form.alternate_contact_number} onChange={(e) => update("alternate_contact_number", e.target.value)} /></Field><div><span className="mb-1.5 block text-sm text-white/60">Delivery type</span><div className="grid grid-cols-2 gap-2"><button type="button" onClick={() => update("delivery_type", "hostel")} className={`rounded-xl border p-3 text-sm font-semibold ${form.delivery_type === "hostel" ? "border-yellow-400 bg-yellow-400 text-black" : "border-white/10 bg-black/30 text-white"}`}>Hostel</button><button type="button" onClick={() => update("delivery_type", "dayscholar")} className={`rounded-xl border p-3 text-sm font-semibold ${form.delivery_type === "dayscholar" ? "border-yellow-400 bg-yellow-400 text-black" : "border-white/10 bg-black/30 text-white"}`}>Day Scholar</button></div></div>
      {form.delivery_type === "hostel" && <Field label="Hostel"><select value={form.hostel_name} onChange={(e) => update("hostel_name", e.target.value)} className="checkout-hostel-select"><option value="">Select hostel</option>{hostels.map((name) => <option key={name} value={name}>{name}</option>)}</select></Field>}
    </div><LoadingButton onClick={() => valid ? setStep("payment") : toast.error("Please complete all required details")} disabled={!valid} className="mt-5 w-full rounded-xl bg-yellow-400 px-5 py-3.5 font-bold text-black">Next</LoadingButton></section>}
    {step === "payment" && <section className="premium-card rounded-2xl border border-white/10 bg-white/[.03] p-5"><button type="button" onClick={() => setStep("details")} className="mb-4 text-sm text-white/60">Edit delivery details</button><h2 className="font-bold text-white">Choose payment method</h2><div className="mt-4 grid gap-3 sm:grid-cols-2">
      <button onClick={() => setMethod("online")} className={`rounded-xl border p-4 text-left ${method === "online" ? "border-yellow-400 bg-yellow-400/10" : "border-white/10"}`}><CreditCard className="h-5 w-5 text-yellow-300" /><b className="mt-2 block text-white">Pay Online</b></button>
      <button onClick={() => setMethod("cod")} className={`rounded-xl border p-4 text-left ${method === "cod" ? "border-yellow-400 bg-yellow-400/10" : "border-white/10"}`}><MessageCircle className="h-5 w-5 text-yellow-300" /><b className="mt-2 block text-white">Cash on Delivery</b><span className="text-xs text-white/55">Complete your request on WhatsApp</span></button>
    </div><div className="mt-5 rounded-xl bg-black/30 p-4 text-sm text-white/70">Total payable <b className="float-right text-lg text-yellow-300">₹{Math.round(total)}</b></div>
    {method === "online" ? <LoadingButton onClick={startOnlinePayment} loading={loading} disabled={!valid} className="mt-5 w-full rounded-xl bg-yellow-400 px-5 py-3.5 font-bold text-black"><ShieldCheck className="h-5 w-5" />Pay now</LoadingButton> : <><label className="mt-5 flex gap-3 rounded-xl border border-yellow-400/20 bg-yellow-400/5 p-4 text-sm text-white/75"><input type="checkbox" checked={codReady} onChange={(e) => setCodReady(e.target.checked)} />I understand that my books are printed specifically according to my requirements. Once printing starts, cancellation or changes will not be allowed.</label><LoadingButton onClick={continueCod} disabled={!valid || !codReady} className="mt-4 w-full rounded-xl bg-[#25D366] px-5 py-3.5 font-bold text-black"><MessageCircle className="h-5 w-5" />Continue to WhatsApp</LoadingButton><p className="mt-2 text-center text-xs text-white/45">Your COD request is handled through WhatsApp. Please send the prefilled message to complete your request.</p></>}
    </section>}</div></div>
}
function Field({ label, children, wide = false }) { return <label className={wide ? "md:col-span-2" : ""}><span className="mb-1.5 block text-sm text-white/60">{label}</span>{children && <div style={{ colorScheme: "dark" }} className="[&_input]:w-full [&_input]:rounded-xl [&_input]:border [&_input]:border-white/10 [&_input]:bg-black/30 [&_input]:p-3 [&_input]:text-white [&_select]:w-full [&_select]:rounded-xl [&_select]:border [&_select]:border-white/10 [&_select]:bg-black/30 [&_select]:p-3 [&_select]:text-white [&_textarea]:w-full [&_textarea]:rounded-xl [&_textarea]:border [&_textarea]:border-white/10 [&_textarea]:bg-black/30 [&_textarea]:p-3 [&_textarea]:text-white">{children}</div>}</label> }
export default Checkout
