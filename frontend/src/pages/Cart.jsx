import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useNavigate } from "react-router-dom"
import { AnimatePresence, motion } from "framer-motion"
import { createPortal } from "react-dom"
import { BookOpen, CheckCircle2, Gift, Ticket, Upload, X, XCircle, Zap } from "lucide-react"
import API from "../api/api"
import EmptyState from "../components/EmptyState"
import emptyCartImage from "../assets/empty-states/empty-cart.png"
import toast from "react-hot-toast"
import { isLoggedIn } from "../utils/auth"
import { getApiErrorMessage } from "../utils/apiError"

const APPLIED_COUPON_KEY = "batprint.appliedCoupon"
const APPLIED_REWARD_KEY = "batprint.referralRewardApplied"

function useDebouncedSync(delay = 500) {
  const pending = useRef(new Map())
  const timers = useRef(new Map())
  const schedule = useCallback((key, callback) => {
    clearTimeout(timers.current.get(key))
    pending.current.set(key, callback)
    timers.current.set(key, setTimeout(async () => {
      const next = pending.current.get(key)
      pending.current.delete(key)
      timers.current.delete(key)
      if (next) await next()
    }, delay))
  }, [delay])
  const flush = useCallback(async () => {
    for (const timer of timers.current.values()) clearTimeout(timer)
    timers.current.clear()
    const callbacks = [...pending.current.values()]
    pending.current.clear()
    await Promise.allSettled(callbacks.map((callback) => callback()))
  }, [])
  useEffect(() => () => { for (const timer of timers.current.values()) clearTimeout(timer) }, [])
  return { schedule, flush }
}

const speedLabel = (speed) => speed === "fastest" ? "Fastest" : speed === "faster" ? "Faster" : "Standard"

function Cart() {
  const navigate = useNavigate()
  const [cart, setCart] = useState([])
  const [loading, setLoading] = useState(true)
  const [removingId, setRemovingId] = useState(null)
  const [couponCode, setCouponCode] = useState("")
  const [appliedCoupon, setAppliedCoupon] = useState(null)
  const [couponLoading, setCouponLoading] = useState(false)
  const [wallet, setWallet] = useState(null)
  const [rewardApplied, setRewardApplied] = useState(false)
  const [rewardLoading, setRewardLoading] = useState(false)
  const [deliveryOptions, setDeliveryOptions] = useState(null)
  const [deliveryOpen, setDeliveryOpen] = useState(false)
  const [deliverySaving, setDeliverySaving] = useState(false)
  const [selectedDeliverySpeed, setSelectedDeliverySpeed] = useState("standard")
  const [modalSelectedIds, setModalSelectedIds] = useState([])
  const [modalItemSpeeds, setModalItemSpeeds] = useState({})
  const { schedule, flush } = useDebouncedSync()

  const bookTotal = useMemo(() => cart.reduce((sum, item) => sum + Number(item.total_price || 0), 0), [cart])
  const deliveryUpgradeTotal = useMemo(() => cart.reduce((sum, item) => sum + Number(item.delivery_total_charge || 0), 0), [cart])
  const modalDeliveryTotal = useMemo(() => cart.reduce((sum, item) => {
    if (!modalSelectedIds.includes(item.id)) return sum
    return sum + Number(deliveryOptions?.[modalItemSpeeds[item.id] || "standard"]?.price || 0) * Number(item.quantity || 0)
  }, 0), [cart, deliveryOptions, modalItemSpeeds, modalSelectedIds])
  const hasUnsavedDeliveryChanges = useMemo(() => cart.some((item) => {
    const selected = modalSelectedIds.includes(item.id)
    const nextSpeed = selected ? (modalItemSpeeds[item.id] || "standard") : "standard"
    return nextSpeed !== (item.delivery_speed || "standard")
  }), [cart, modalItemSpeeds, modalSelectedIds])
  const discountedBookTotal = Math.max(0, bookTotal - Number(appliedCoupon?.discount || 0))
  const payableBeforeReward = discountedBookTotal + deliveryUpgradeTotal
  const rewardCap = useMemo(() => {
    if (!wallet?.wallet_enabled) return 0
    const maximum = wallet.wallet_only_orders ? payableBeforeReward : payableBeforeReward - 1
    return Math.max(0, Math.floor(Math.min(Number(wallet.available || 0), maximum) * 100) / 100)
  }, [payableBeforeReward, wallet])
  const rewardAmount = rewardApplied ? rewardCap : 0
  const finalPayable = Math.max(0, payableBeforeReward - rewardAmount)

  const clearAppliedCoupon = useCallback((notify = false) => {
    if (notify && appliedCoupon) toast("Cart changed. Apply the coupon again to refresh your discount.")
    sessionStorage.removeItem(APPLIED_COUPON_KEY)
    setAppliedCoupon(null)
  }, [appliedCoupon])

  const fetchCart = useCallback(async () => {
    if (!isLoggedIn()) {
      setLoading(false)
      navigate("/login", { replace: true })
      return
    }
    try {
      const [cartResponse, walletResponse, deliveryResponse] = await Promise.all([
        API.get("/cart"),
        API.get("/wallet/balance", { cache: false }).catch(() => null),
        API.get("/delivery-options", { cache: false }).catch(() => null),
      ])
      setCart(cartResponse.data.items || [])
      setWallet(walletResponse?.data || null)
      setDeliveryOptions(deliveryResponse?.data?.options || null)
      const savedReward = Number(sessionStorage.getItem(APPLIED_REWARD_KEY)) > 0
      setRewardApplied(Boolean(savedReward && walletResponse?.data?.available > 0))
      const savedCoupon = savedReward ? null : sessionStorage.getItem(APPLIED_COUPON_KEY)
      if (savedCoupon) {
        setCouponCode(savedCoupon)
        try {
          const coupon = await API.post("/cart/coupon/apply", { code: savedCoupon })
          setAppliedCoupon(coupon.data)
        } catch {
          sessionStorage.removeItem(APPLIED_COUPON_KEY)
        }
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to load your cart."))
    } finally {
      setLoading(false)
    }
  }, [navigate])

  useEffect(() => { fetchCart() }, [fetchCart])
  useEffect(() => {
    if (rewardApplied && wallet) sessionStorage.setItem(APPLIED_REWARD_KEY, String(rewardCap))
  }, [rewardApplied, rewardCap, wallet])
  useEffect(() => {
    if (!deliveryOpen) return undefined
    const previousOverflow = document.body.style.overflow
    const onKeyDown = (event) => { if (event.key === "Escape" && !deliverySaving && !hasUnsavedDeliveryChanges) setDeliveryOpen(false) }
    document.body.style.overflow = "hidden"
    window.addEventListener("keydown", onKeyDown)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener("keydown", onKeyDown)
    }
  }, [deliveryOpen, deliverySaving, hasUnsavedDeliveryChanges])

  const removeItem = useCallback(async (id) => {
    const previous = cart
    setRemovingId(id)
    setCart((current) => current.filter((item) => item.id !== id))
    clearAppliedCoupon(true)
    try {
      await API.delete(`/cart/items/${id}`)
      toast.success("Removed from cart")
    } catch (error) {
      setCart(previous)
      toast.error(getApiErrorMessage(error, "Unable to remove item."))
    } finally { setRemovingId(null) }
  }, [cart, clearAppliedCoupon])

  const updateQuantity = useCallback((item, quantity) => {
    if (quantity <= 0) { removeItem(item.id); return }
    setCart((current) => current.map((entry) => entry.id === item.id ? {
      ...entry,
      quantity,
      total_price: Number(entry.unit_price || 0) * quantity,
      delivery_total_charge: Number(entry.delivery_price_per_book || 0) * quantity,
    } : entry))
    clearAppliedCoupon(true)
    schedule(item.id, async () => {
      try { await API.patch(`/cart/items/${item.id}`, { quantity }) }
      catch (error) { toast.error(getApiErrorMessage(error, "Unable to update quantity.")); fetchCart() }
    })
  }, [clearAppliedCoupon, fetchCart, removeItem, schedule])

  const openDeliveryModal = useCallback(() => {
    const upgraded = cart.filter((item) => item.delivery_speed && item.delivery_speed !== "standard")
    const initial = upgraded.length ? upgraded : cart
    setModalSelectedIds(initial.map((item) => item.id))
    setModalItemSpeeds(Object.fromEntries(cart.map((item) => [item.id, item.delivery_speed || "standard"])))
    setSelectedDeliverySpeed(upgraded[0]?.delivery_speed || "standard")
    setDeliveryOpen(true)
  }, [cart])

  const chooseDeliverySpeed = useCallback((speed) => {
    setSelectedDeliverySpeed(speed)
    setModalItemSpeeds((current) => {
      const next = { ...current }
      modalSelectedIds.forEach((id) => { next[id] = speed })
      return next
    })
  }, [modalSelectedIds])

  const toggleModalItem = useCallback((id) => {
    setModalSelectedIds((current) => current.includes(id) ? current.filter((itemId) => itemId !== id) : [...current, id])
  }, [])

  const applyDeliveryChanges = useCallback(async () => {
    try {
      await flush()
      setDeliverySaving(true)
      const responses = await Promise.all(cart.map((item) => {
        const speed = modalSelectedIds.includes(item.id) ? (modalItemSpeeds[item.id] || "standard") : "standard"
        return API.patch(`/cart/items/${item.id}`, { delivery_speed: speed })
      }))
      const itemsById = new Map(responses.map((response) => [response.data.id, response.data]))
      setCart((current) => current.map((item) => itemsById.get(item.id) || item))
      clearAppliedCoupon(true)
      setDeliveryOpen(false)
      toast.success("Delivery preferences updated.")
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to update delivery preferences."))
      fetchCart()
    } finally { setDeliverySaving(false) }
  }, [cart, clearAppliedCoupon, fetchCart, flush, modalItemSpeeds, modalSelectedIds])

  const applyCoupon = useCallback(async () => {
    const code = couponCode.trim().toUpperCase()
    if (!code) { toast.error("Please enter a coupon code."); return }
    try {
      await flush()
      setCouponLoading(true)
      const response = await API.post("/cart/coupon/apply", { code })
      setAppliedCoupon(response.data)
      setCouponCode(response.data.code)
      sessionStorage.setItem(APPLIED_COUPON_KEY, response.data.code)
      toast.success(response.data.message || "Coupon applied")
    } catch (error) { toast.error(getApiErrorMessage(error, "Coupon does not exist.")) }
    finally { setCouponLoading(false) }
  }, [couponCode, flush])

  const applyReward = useCallback(async () => {
    if (!rewardCap) return
    try {
      await flush()
      setRewardLoading(true)
      await API.post("/cart/wallet/preview", { wallet_amount: rewardCap, coupon_code: appliedCoupon?.code || null })
      sessionStorage.setItem(APPLIED_REWARD_KEY, String(rewardCap))
      setRewardApplied(true)
      toast.success(`₹${rewardCap} referral reward applied`)
    } catch (error) { toast.error(getApiErrorMessage(error, "Unable to apply referral reward.")) }
    finally { setRewardLoading(false) }
  }, [appliedCoupon?.code, flush, rewardCap])

  const removeReward = () => {
    sessionStorage.removeItem(APPLIED_REWARD_KEY)
    setRewardApplied(false)
    toast.success("Referral reward removed")
  }

  return (
    <div className="px-4 pb-36 pt-24">
      <div className="mx-auto max-w-2xl">
        <div className="mb-5 flex items-center justify-between gap-3">
          <h1 className="text-2xl font-bold text-yellow-400">Cart</h1>
          {cart.length > 0 && <button type="button" onClick={openDeliveryModal} className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-yellow-400/60 bg-black px-3 py-2 text-sm font-semibold text-yellow-300 transition hover:border-yellow-300 hover:bg-yellow-400/10"><Zap className="h-4 w-4" />Get Books Faster</button>}
        </div>

        {loading && [1, 2].map((item) => <div key={item} className="mb-4 h-32 animate-pulse rounded-xl border border-white/10 bg-white/5" />)}
        {!loading && cart.length === 0 && <EmptyState image={emptyCartImage} imageWidth={640} imageHeight={531} imageAlt="Your cart is empty" title={<>Your Cart is <span className="text-yellow-400">Empty</span></>} primary={{ label: "Browse Books", icon: <BookOpen className="h-[18px] w-[18px]" />, onClick: () => navigate("/") }} secondary={{ label: "Upload a PDF", icon: <Upload className="h-[18px] w-[18px]" />, onClick: () => navigate("/upload") }}><p>Looks like you haven&apos;t added anything yet.</p></EmptyState>}

        <div className="stagger-list">
          {cart.map((item) => <motion.div key={item.id} layout className="premium-card mb-4 rounded-xl border border-white/10 bg-white/5 p-4" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.22 }}><div className="flex items-start justify-between gap-3"><div className="min-w-0 flex-1"><p className="truncate font-semibold text-white">{item.item_name}</p><p className="mt-1 text-sm text-white/45">{item.mode || "-"} • {item.print_type === "single" ? "Single Side" : item.print_type === "double" ? "Double Side" : item.print_type || "-"}</p>{item.delivery_speed && item.delivery_speed !== "standard" && <p className="mt-2 text-xs font-semibold text-yellow-300">{speedLabel(item.delivery_speed)} delivery · +₹{Math.round(item.delivery_total_charge || 0)}</p>}{item.leave_date && <p className="mt-1 text-xs text-white/40">Leave: {item.leave_date}{item.leave_to_date ? ` to ${item.leave_to_date}` : ""}</p>}{item.request_reason && <p className="mt-1 text-xs text-white/40">Reason: {item.request_reason}</p>}{item.upload && <p className="mt-1 text-xs text-white/40">Pages: {item.upload.total_pages}</p>}</div><p className="whitespace-nowrap text-lg font-bold text-yellow-400">₹{Math.round(item.total_price || 0)}</p></div><div className="mt-3 flex items-center justify-between"><div className="flex items-center gap-1"><button type="button" onClick={() => updateQuantity(item, item.quantity - 1)} className="cart-qty-btn" aria-label="Decrease quantity">−</button><span className="cart-qty-display">{item.quantity}</span><button type="button" onClick={() => updateQuantity(item, item.quantity + 1)} className="cart-qty-btn" aria-label="Increase quantity">+</button></div><button type="button" onClick={() => removeItem(item.id)} disabled={removingId === item.id} className="text-sm font-medium text-red-400/70 transition hover:text-red-400 disabled:opacity-40">Remove</button></div></motion.div>)}
        </div>

        {cart.length > 0 && <><section className="premium-card mt-6 rounded-2xl border border-white/10 bg-[#171717] p-3 sm:p-4"><h2 className="text-base font-bold text-white">Save More</h2><div className="mt-3 grid gap-3 sm:mt-4 sm:gap-4 lg:grid-cols-[minmax(0,.82fr)_minmax(0,1.18fr)] lg:divide-x lg:divide-white/10"><div className="relative flex min-w-0 items-center gap-3 lg:items-start lg:pr-4"><Gift className={`mt-0.5 h-5 w-5 shrink-0 ${rewardApplied ? "text-emerald-300" : "text-yellow-300"}`} /><div className="min-w-0 flex-1 pr-20 lg:pr-0"><p className="text-sm font-bold text-white">Referral Reward</p><p className="mt-1 text-xs text-white/50">Available balance: ₹{Number(wallet?.available || 0)}</p>{rewardApplied && <p className="mt-1 flex items-center gap-1 text-xs font-medium text-emerald-300"><CheckCircle2 className="h-3.5 w-3.5" />₹{rewardAmount} applied</p>}<div className="mt-3">{rewardApplied ? <button type="button" onClick={removeReward} className="absolute right-0 top-1 text-xs font-semibold text-red-300 transition hover:text-red-200 lg:static">Remove</button> : <button type="button" onClick={applyReward} disabled={!rewardCap || rewardLoading} className="absolute right-0 top-1 shrink-0 rounded-lg border border-yellow-400/55 px-3 py-2 text-xs font-bold text-yellow-300 transition hover:bg-yellow-400 hover:text-black disabled:cursor-not-allowed disabled:opacity-45 lg:static">{rewardLoading ? "Applying..." : `Use ₹${rewardCap}`}</button>}</div></div></div><div className="min-w-0 border-t border-white/10 pt-3 lg:border-t-0 lg:pt-0 lg:pl-4"><div className="flex items-center gap-2"><Ticket className="h-5 w-5 shrink-0 text-yellow-300" /><div><p className="text-sm font-bold text-white">Coupon Code</p><p className="text-xs text-white/50">Apply a valid coupon for extra savings</p></div></div><div className="mt-3 flex gap-2"><input value={couponCode} onChange={(event) => setCouponCode(event.target.value.toUpperCase())} onKeyDown={(event) => event.key === "Enter" && applyCoupon()} placeholder="Enter coupon code" className="min-w-0 flex-1 rounded-lg border border-white/10 bg-black/25 px-3 py-2.5 text-sm text-white outline-none transition focus:border-yellow-400/60" />{appliedCoupon ? <button type="button" onClick={() => { clearAppliedCoupon(); setCouponCode("") }} className="rounded-lg border border-red-400/30 px-3 text-red-300" aria-label="Remove coupon"><XCircle className="h-5 w-5" /></button> : <button type="button" onClick={applyCoupon} disabled={couponLoading} className="shrink-0 rounded-lg bg-yellow-400 px-3 text-sm font-bold text-black transition hover:bg-yellow-300 disabled:opacity-50 sm:px-4">{couponLoading ? "Applying..." : "Apply"}</button>}</div>{appliedCoupon && <p className="mt-2 flex items-center gap-1.5 text-xs font-medium text-emerald-300"><CheckCircle2 className="h-3.5 w-3.5" />{appliedCoupon.code} applied · You saved ₹{Math.round(appliedCoupon.savings || 0)}</p>}</div></div></section>
          <div className="premium-card mt-4 rounded-2xl border border-white/10 bg-[#171717] p-4"><div className="space-y-3"><div className="flex justify-between text-sm"><span className="text-white/60">Subtotal</span><span className="font-semibold text-white">₹{Math.round(bookTotal)}</span></div>{deliveryUpgradeTotal > 0 && <div className="flex justify-between text-sm"><span className="text-yellow-300">Faster Delivery</span><span className="font-semibold text-yellow-300">+ ₹{Math.round(deliveryUpgradeTotal)}</span></div>}{rewardApplied && <div className="flex justify-between text-sm"><span className="text-emerald-300">Referral Discount</span><span className="font-semibold text-emerald-300">- ₹{rewardAmount}</span></div>}{appliedCoupon && <div className="flex justify-between text-sm"><span className="text-emerald-300">Coupon Discount</span><span className="font-semibold text-emerald-300">- ₹{Math.round(appliedCoupon.discount || 0)}</span></div>}<div className="h-px bg-white/10" /><div className="flex items-center justify-between"><span className="font-bold text-white">Final Payable</span><span className="text-2xl font-bold text-yellow-400">₹{Math.round(finalPayable)}</span></div></div></div>
          <button type="button" onClick={async () => { await flush(); navigate("/checkout") }} className="mt-6 w-full rounded-xl bg-yellow-400 py-3 font-semibold text-black transition hover:bg-yellow-300">Proceed to Checkout</button>
        </>}
      </div>

      {createPortal(<AnimatePresence>{deliveryOpen && deliveryOptions && <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/75 px-[3vw] py-[max(1rem,env(safe-area-inset-top))] backdrop-blur-sm" onMouseDown={(event) => { if (event.target === event.currentTarget && !deliverySaving && !hasUnsavedDeliveryChanges) setDeliveryOpen(false) }}><motion.div role="dialog" aria-modal="true" aria-labelledby="delivery-modal-title" initial={{ opacity: 0, y: 20, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 20, scale: 0.98 }} className="flex max-h-[90dvh] w-[94vw] max-w-[960px] flex-col overflow-hidden rounded-2xl border border-yellow-400/30 bg-[#111111] shadow-2xl sm:max-h-[88vh]"><div className="shrink-0 border-b border-white/10 px-5 py-4 sm:px-6"><div className="flex items-start justify-between gap-4"><div><div className="flex items-center gap-2 text-yellow-300"><Zap className="h-5 w-5" /><h2 id="delivery-modal-title" className="text-xl font-bold text-white">Get Books Faster</h2></div><p className="mt-1 text-sm text-white/55">Choose how quickly you want your books delivered.</p></div><button type="button" onClick={() => setDeliveryOpen(false)} disabled={deliverySaving} aria-label="Close faster delivery" className="rounded-lg p-2 text-white/60 transition hover:bg-white/10 hover:text-white"><X className="h-5 w-5" /></button></div></div><div className="min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-6"><div className="grid grid-cols-3 gap-2 sm:gap-3">{["standard", "faster", "fastest"].map((speed) => { const option = deliveryOptions[speed]; const unavailable = !option?.enabled && speed !== "standard"; const chosen = selectedDeliverySpeed === speed; return <button key={speed} type="button" disabled={unavailable} onClick={() => chooseDeliverySpeed(speed)} className={`rounded-xl border p-2 text-left transition sm:p-4 ${chosen ? "border-yellow-400 bg-yellow-400/[0.10]" : "border-white/15 bg-black/25"} disabled:cursor-not-allowed disabled:opacity-40`}><span className={`flex h-4 w-4 items-center justify-center rounded-full border ${chosen ? "border-yellow-300" : "border-white/40"}`}>{chosen && <span className="h-2 w-2 rounded-full bg-yellow-300" />}</span><p className="mt-1 text-xs font-semibold text-white sm:mt-2 sm:text-base">{speedLabel(speed)}</p><p className="mt-1 text-[10px] leading-tight text-white/50 sm:text-xs">{speed === "standard" ? "Free delivery" : "Priority delivery"}</p><p className="mt-1 text-[10px] leading-tight text-white/65 sm:mt-2 sm:text-sm">{option?.estimated || "Regular delivery"}</p><p className="mt-1 text-[10px] font-bold text-yellow-300 sm:text-sm">{Number(option?.price || 0) ? `+₹${option.price} per book` : "Free"}</p></button>})}</div><div className="mt-6"><div className="flex flex-wrap items-center justify-between gap-3"><div><h3 className="font-semibold text-white">Select books for faster delivery</h3><p className="mt-1 text-xs text-white/50">Choose the books that should use the selected delivery speed.</p></div><div className="flex gap-3 text-xs font-semibold"><button type="button" onClick={() => setModalSelectedIds(cart.map((item) => item.id))} className="text-yellow-300 hover:text-yellow-200">Select All</button><button type="button" onClick={() => setModalSelectedIds([])} className="text-white/55 hover:text-white">Deselect All</button></div></div><div className="mt-3 divide-y divide-white/10 rounded-xl border border-white/10 bg-black/20">{cart.map((item) => { const selected = modalSelectedIds.includes(item.id); const speed = modalItemSpeeds[item.id] || "standard"; const charge = selected ? Number(deliveryOptions[speed]?.price || 0) * Number(item.quantity || 0) : 0; return <div key={item.id} className="flex items-center gap-2 p-3 sm:gap-3"><input type="checkbox" checked={selected} onChange={() => toggleModalItem(item.id)} className="h-5 w-5 shrink-0 accent-yellow-400" aria-label={`Select ${item.item_name}`} /><div className="min-w-0 flex-1"><p className="truncate text-sm font-semibold text-white">{item.item_name}</p><p className="mt-0.5 text-xs text-white/50">Quantity: {item.quantity} · {selected ? `${speedLabel(speed)} delivery` : "Standard delivery"}</p></div><div className="w-[94px] shrink-0 sm:w-auto"><label className="sr-only" htmlFor={`delivery-speed-${item.id}`}>Delivery speed for {item.item_name}</label><select id={`delivery-speed-${item.id}`} value={speed} disabled={!selected} onChange={(event) => setModalItemSpeeds((current) => ({ ...current, [item.id]: event.target.value }))} className="w-full rounded-lg border border-white/10 bg-[#181818] px-1.5 py-1.5 text-xs text-white disabled:opacity-45 sm:px-2"><option value="standard">Standard</option>{deliveryOptions.faster?.enabled && <option value="faster">Faster</option>}{deliveryOptions.fastest?.enabled && <option value="fastest">Fastest</option>}</select></div><p className="w-12 shrink-0 text-right text-xs font-semibold text-yellow-300 sm:w-16 sm:text-sm">{charge ? `+₹${Math.round(charge)}` : "Free"}</p></div>})}</div></div></div><div className="shrink-0 border-t border-white/10 bg-[#141414] px-5 py-4 pb-[max(1rem,env(safe-area-inset-bottom))] sm:px-6"><div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between"><div><p className="text-sm text-white/60">Selected books: <span className="font-semibold text-white">{modalSelectedIds.length}</span></p><p className="text-sm text-yellow-300">Additional delivery charges: <span className="font-semibold">₹{Math.round(modalDeliveryTotal)}</span></p></div><div className="flex gap-3"><button type="button" onClick={() => setDeliveryOpen(false)} disabled={deliverySaving} className="flex-1 rounded-xl border border-white/15 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-white/5 disabled:opacity-50">Cancel</button><button type="button" onClick={applyDeliveryChanges} disabled={deliverySaving} className="flex-1 rounded-xl bg-yellow-400 px-5 py-2.5 text-sm font-bold text-black transition hover:bg-yellow-300 disabled:opacity-60">{deliverySaving ? "Applying..." : "Apply"}</button></div></div></div></motion.div></motion.div>}</AnimatePresence>, document.body)}

      <style>{`.cart-qty-btn{display:flex;align-items:center;justify-content:center;width:36px;height:36px;border-radius:10px;border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.06);color:#fff;font-size:18px;transition:transform 140ms ease,background 140ms ease}.cart-qty-btn:hover{background:rgba(255,255,255,.12)}.cart-qty-btn:active{transform:scale(.9)}.cart-qty-display{min-width:32px;text-align:center;font-size:15px;font-weight:700;color:#fff}`}</style>
    </div>
  )
}

export default Cart
