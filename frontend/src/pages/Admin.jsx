import { useEffect, useMemo, useState, useCallback, useRef } from "react"
import { useNavigate, useParams } from "react-router-dom"
import { motion } from "framer-motion"
import { 
  ShieldCheck, Search, Download, Printer, Truck, CheckCircle2, BookOpen,
  XCircle, Clock, Package, MessageSquare, Image, MoreVertical,
  ChevronRight, ArrowRight, User, Phone, MapPin, Hash, Trash2,
  FileText, ExternalLink, Filter, RefreshCw, TicketPercent, CreditCard, Gift, Star, Zap
} from "lucide-react"
import API, { API_BASE_URL } from "../api/api"
import toast from "react-hot-toast"
import { isLoggedIn } from "../utils/auth"
import { getApiErrorMessage } from "../utils/apiError"
import DeliveryQueue from "../components/DeliveryQueue"
import BookCatalogManager from "../components/admin/BookCatalogManager"
import ReferralManager from "../components/admin/ReferralManager"

const ADMIN_TABS = [
  { id: "approved", label: "Paid Orders", icon: Clock },
  { id: "batches", label: "Print Batches", icon: Printer },
  { id: "delivery", label: "Delivery", icon: Truck },
  { id: "catalog", label: "Books", icon: BookOpen },
  { id: "prices", label: "Prices", icon: Hash },
  { id: "coupons", label: "Coupons", icon: TicketPercent },
  { id: "referrals", label: "Referrals", icon: Gift },
  { id: "feedback", label: "Feedback", icon: Star },
  { id: "faster-delivery", label: "Faster Delivery", icon: Zap },
  { id: "settings", label: "Settings", icon: CreditCard },
  { id: "history", label: "History", icon: Package },
  { id: "support", label: "Support", icon: MessageSquare },
  { id: "banners", label: "Banners", icon: Image },
]

const TAB_ALIASES = {
  "": "approved",
  orders: "approved",
  printing: "approved",
  "print-queue": "batches",
  batch: "batches",
  books: "catalog",
  pricing: "prices",
  coupon: "coupons",
  referral: "referrals",
  payment: "settings",
  "payment-settings": "settings",
  delivery: "faster-delivery",
}

const normalizeTab = (value, fallback = "approved") => {
  const raw = String(value || fallback).replace(/^\/+|\/+$/g, "")
  const normalized = TAB_ALIASES[raw] || raw
  return ADMIN_TABS.some((tab) => tab.id === normalized) ? normalized : fallback
}

const formatAmount = (value) => `₹${Math.round(Number(value || 0))}`
const formatDate = (value) => (value ? new Date(value).toLocaleString("en-IN", {
  day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"
}) : "-")

function Admin({ defaultSection = "verification" }) {
  const navigate = useNavigate()
  const { "*": sectionParam } = useParams()
  const [activeTab, setActiveTab] = useState("verification")

  useEffect(() => {
    setActiveTab(normalizeTab(sectionParam, normalizeTab(defaultSection)))
  }, [sectionParam, defaultSection])

  const handleTabChange = (id) => {
    const nextTab = normalizeTab(id)
    setActiveTab(nextTab)
    navigate(`/admin/${nextTab}`)
  }
  const [orders, setOrders] = useState([])
  const [batches, setBatches] = useState([])
  const [catalogBooks, setCatalogBooks] = useState([])
  const [catalogLoaded, setCatalogLoaded] = useState(false)
  const [catalogLoading, setCatalogLoading] = useState(false)
  const [coupons, setCoupons] = useState([])
  const [couponsLoaded, setCouponsLoaded] = useState(false)
  const [couponsLoading, setCouponsLoading] = useState(false)
  const [banners, setBanners] = useState([])
  const [bannersLoaded, setBannersLoaded] = useState(false)
  const [bannersLoading, setBannersLoading] = useState(false)
  const [supportThreads, setSupportThreads] = useState([])
  const [supportLoaded, setSupportLoaded] = useState(false)
  const [activeThread, setActiveThread] = useState(null)
  const [messages, setMessages] = useState([])
  const [newMessage, setNewMessage] = useState("")
  const [loading, setLoading] = useState(true)
  const [actionLoading, setActionLoading] = useState("")
  const [search, setSearch] = useState("")
  const [selectedOrders, setSelectedOrders] = useState([])
  const [selectedBatch, setSelectedBatch] = useState(null)
  const [batchApiUnavailable, setBatchApiUnavailable] = useState(false)
  const [paymentSettings, setPaymentSettings] = useState({ upi_id: "", footer_contact_number: "" })
  const [paymentSettingsLoaded, setPaymentSettingsLoaded] = useState(false)
  const [paymentSettingsLoading, setPaymentSettingsLoading] = useState(false)
  const [paymentSettingsSaving, setPaymentSettingsSaving] = useState(false)
  const [paymentSettingsStatus, setPaymentSettingsStatus] = useState(null)
  const [feedback, setFeedback] = useState([])
  const [feedbackSummary, setFeedbackSummary] = useState({ total: 0, average: 0, distribution: {} })
  const [feedbackLoaded, setFeedbackLoaded] = useState(false)
  const [feedbackLoading, setFeedbackLoading] = useState(false)
  const [feedbackError, setFeedbackError] = useState("")
  const [deliveryConfig, setDeliveryConfig] = useState(null)
  const [deliveryConfigLoading, setDeliveryConfigLoading] = useState(false)
  const [deliveryConfigSaving, setDeliveryConfigSaving] = useState(false)
  const [priorityOrders, setPriorityOrders] = useState([])
  const [priorityTab, setPriorityTab] = useState("pricing")
  const [priorityStatusFilter, setPriorityStatusFilter] = useState("all")
  const [prioritySpeedFilter, setPrioritySpeedFilter] = useState("all")
  const [priorityActionLoading, setPriorityActionLoading] = useState("")
  const [pdfPricing, setPdfPricing] = useState({
    customer_single_rate: "",
    customer_double_rate: "",
    customer_additional_charge: "",
    vendor_single_rate: "",
    vendor_double_rate: "",
    vendor_additional_charge: "",
  })
  const [pdfPricingLoaded, setPdfPricingLoaded] = useState(false)
  const [pdfPricingLoading, setPdfPricingLoading] = useState(false)
  const [pdfPricingSaving, setPdfPricingSaving] = useState(false)
  
  const [bannerForm, setBannerForm] = useState({
    title: "", subtitle: "", link: "", clickable: false, active: true, image: null
  })
  const [editingBannerId, setEditingBannerId] = useState(null)
  const [couponForm, setCouponForm] = useState({
    code: "",
    discount_type: "fixed",
    discount_value: "",
    usage_type: "unlimited",
    max_uses: "",
    min_cart_value: "",
    max_cart_value: "",
    status: "active",
  })
  const [editingCouponId, setEditingCouponId] = useState(null)

  const messagesEndRef = useRef(null)
  const selectAllApprovedRef = useRef(null)


  const fetchData = useCallback(async () => {
    if (!isLoggedIn()) {
      navigate("/login")
      return
    }

    try {
      setLoading(true)
      const results = await Promise.allSettled([
        API.get("/admin/orders"),
        API.get("/admin/batches"),
      ])

      if (results[0].status === "fulfilled") setOrders(results[0].value.data || [])
      const batchUnavailable = [404, 405].includes(results[1].reason?.response?.status)
      if (results[1].status === "fulfilled") {
        setBatches(results[1].value.data || [])
        setBatchApiUnavailable(false)
      } else if (batchUnavailable) {
        setBatchApiUnavailable(true)
        setBatches([])
      }

      const failed = results.filter((result) => result.status === "rejected")
      if (failed.length > 0 && !(batchUnavailable && failed.length === 1)) {
        toast.error("Some workflow data could not be loaded")
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Failed to load admin data"))
    } finally {
      setLoading(false)
    }
  }, [navigate])

  const fetchCatalogBooks = useCallback(async (force = false) => {
    if (catalogLoading || (!force && catalogLoaded)) return

    try {
      setCatalogLoading(true)
      const response = await API.get("/admin/books", { cache: false })
      setCatalogBooks(Array.isArray(response.data) ? response.data : [])
      setCatalogLoaded(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Failed to load book catalogue"))
    } finally {
      setCatalogLoading(false)
    }
  }, [catalogLoaded, catalogLoading])

  const fetchCoupons = useCallback(async (force = false) => {
    if (couponsLoading || (!force && couponsLoaded)) return

    try {
      setCouponsLoading(true)
      const response = await API.get("/admin/coupons", { cache: false })
      setCoupons(Array.isArray(response.data) ? response.data : [])
      setCouponsLoaded(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Failed to load coupons"))
    } finally {
      setCouponsLoading(false)
    }
  }, [couponsLoaded, couponsLoading])
  const fetchPaymentSettings = useCallback(async (force = false) => {
    if (paymentSettingsLoading || (!force && paymentSettingsLoaded)) return

    try {
      setPaymentSettingsLoading(true)
      const response = await API.get("/admin/settings/payment", { cache: false })
      setPaymentSettings({
        upi_id: response.data?.upi_id || "",
        footer_contact_number: response.data?.footer_contact_number || "9966030017",
      })
      setPaymentSettingsLoaded(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to load payment settings"))
    } finally {
      setPaymentSettingsLoading(false)
    }
  }, [paymentSettingsLoaded, paymentSettingsLoading])

  const fetchPdfPricing = useCallback(async (force = false) => {
    if (pdfPricingLoading || (!force && pdfPricingLoaded)) return

    try {
      setPdfPricingLoading(true)
      const response = await API.get("/admin/settings/pdf-pricing", { cache: false })
      setPdfPricing({
        customer_single_rate: String(response.data?.customer_single_rate ?? ""),
        customer_double_rate: String(response.data?.customer_double_rate ?? ""),
        customer_additional_charge: String(response.data?.customer_additional_charge ?? ""),
        vendor_single_rate: response.data?.vendor_single_rate == null ? "" : String(response.data.vendor_single_rate),
        vendor_double_rate: response.data?.vendor_double_rate == null ? "" : String(response.data.vendor_double_rate),
        vendor_additional_charge: response.data?.vendor_additional_charge == null ? "" : String(response.data.vendor_additional_charge),
      })
      setPdfPricingLoaded(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to load PDF pricing"))
    } finally {
      setPdfPricingLoading(false)
    }
  }, [pdfPricingLoaded, pdfPricingLoading])

  const fetchFeedback = useCallback(async (force = false) => {
    if (feedbackLoading || (!force && (feedbackLoaded || feedbackError))) return
    try {
      setFeedbackLoading(true)
      setFeedbackError("")
      const response = await API.get("/admin/feedback", { cache: false })
      setFeedback(response.data?.items || [])
      setFeedbackSummary(response.data?.summary || { total: 0, average: 0, distribution: {} })
      setFeedbackLoaded(true)
    } catch (error) {
      const message = getApiErrorMessage(error, "Unable to load feedback")
      setFeedbackError(message)
      toast.error(message)
    } finally {
      setFeedbackLoading(false)
    }
  }, [feedbackError, feedbackLoaded, feedbackLoading])

  const fetchFasterDelivery = useCallback(async () => {
    try {
      setDeliveryConfigLoading(true)
      const [settingsResponse, ordersResponse] = await Promise.all([
        API.get("/admin/faster-delivery/settings", { cache: false }),
        API.get("/admin/faster-delivery/orders", { cache: false }),
      ])
      setDeliveryConfig(settingsResponse.data?.options || null)
      setPriorityOrders(Array.isArray(ordersResponse.data) ? ordersResponse.data : [])
    } catch (error) { toast.error(getApiErrorMessage(error, "Unable to load faster delivery.")) } finally { setDeliveryConfigLoading(false) }
  }, [])

  const fetchBanners = useCallback(async (force = false) => {
    if (bannersLoading || (!force && bannersLoaded)) return

    try {
      setBannersLoading(true)
      const response = await API.get("/admin/banners", { cache: false })
      setBanners(Array.isArray(response.data) ? response.data : [])
      setBannersLoaded(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Failed to load banners"))
    } finally {
      setBannersLoading(false)
    }
  }, [bannersLoaded, bannersLoading])

  const fetchSupportThreads = useCallback(async (force = false) => {
    if (!force && supportLoaded) return

    try {
      const response = await API.get("/admin/support-threads", { cache: false })
      setSupportThreads(Array.isArray(response.data) ? response.data : [])
      setSupportLoaded(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Failed to load support threads"))
    }
  }, [supportLoaded])

  useEffect(() => {
    fetchData()
  }, [fetchData])

  useEffect(() => {
    if (activeTab === "catalog") fetchCatalogBooks()
    if (activeTab === "coupons") fetchCoupons()
    if (activeTab === "prices") fetchPdfPricing()
    if (activeTab === "settings") fetchPaymentSettings()
    if (activeTab === "feedback") fetchFeedback()
    if (activeTab === "faster-delivery") fetchFasterDelivery()
    if (activeTab === "banners") fetchBanners()
    if (activeTab === "support") fetchSupportThreads()
  }, [activeTab, fetchBanners, fetchCatalogBooks, fetchCoupons, fetchFasterDelivery, fetchFeedback, fetchPaymentSettings, fetchPdfPricing, fetchSupportThreads])

  const saveDeliveryConfig = async () => {
    if (!deliveryConfig) return
    try {
      setDeliveryConfigSaving(true)
      const response = await API.put("/admin/faster-delivery/settings", {
        standard_estimated: deliveryConfig.standard.estimated,
        faster_price: Number(deliveryConfig.faster.price),
        faster_estimated: deliveryConfig.faster.estimated,
        faster_enabled: deliveryConfig.faster.enabled,
        fastest_price: Number(deliveryConfig.fastest.price),
        fastest_estimated: deliveryConfig.fastest.estimated,
        fastest_enabled: deliveryConfig.fastest.enabled,
      })
      setDeliveryConfig(response.data.options)
      toast.success(response.data.message || "Faster delivery settings updated.")
    } catch (error) { toast.error(getApiErrorMessage(error, "Unable to save delivery settings.")) } finally { setDeliveryConfigSaving(false) }
  }

  const updatePriorityStatus = async (order, status) => {
    if (status === (order.priority_fulfilment_status || "pending")) return
    setPriorityActionLoading(String(order.id))
    try {
      const response = await API.patch(`/admin/faster-delivery/orders/${order.id}`, { status })
      setPriorityOrders((current) => current.map((item) => item.id === order.id
        ? { ...item, priority_fulfilment_status: response.data.status }
        : item))
      toast.success("Priority delivery status updated")
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to update priority delivery."))
    } finally {
      setPriorityActionLoading("")
    }
  }

  const filteredPriorityOrders = useMemo(() => priorityOrders.filter((order) => (
    (priorityStatusFilter === "all" || (order.priority_fulfilment_status || "pending") === priorityStatusFilter)
    && (prioritySpeedFilter === "all" || (order.priority_speeds || []).includes(prioritySpeedFilter))
  )), [priorityOrders, prioritySpeedFilter, priorityStatusFilter])

  useEffect(() => {
    if (activeThread) {
      const fetchMessages = async () => {
        try {
          const res = await API.get(`/admin/support-threads/${activeThread.id}/messages`)
          setMessages(res.data || [])
        } catch (err) {
          console.error(err)
        }
      }
      fetchMessages()
    }
  }, [activeThread])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages])

  // Filters
  const approvedQueue = useMemo(
    () => orders.filter(o => o.status === "approved" && !o.batch_ref_id),
    [orders]
  )
  const approvedQueueIds = useMemo(() => approvedQueue.map((order) => order.id), [approvedQueue])
  const selectedApprovedCount = useMemo(
    () => approvedQueueIds.filter((id) => selectedOrders.includes(id)).length,
    [approvedQueueIds, selectedOrders]
  )
  const allApprovedSelected = approvedQueueIds.length > 0 && selectedApprovedCount === approvedQueueIds.length
  const hasPartialApprovedSelection = selectedApprovedCount > 0 && selectedApprovedCount < approvedQueueIds.length

  useEffect(() => {
    if (selectAllApprovedRef.current) {
      selectAllApprovedRef.current.indeterminate = hasPartialApprovedSelection
    }
  }, [hasPartialApprovedSelection])

  useEffect(() => {
    setSelectedOrders((current) => current.filter((id) => approvedQueueIds.includes(id)))
  }, [approvedQueueIds])

  const readyForDelivery = useMemo(() => orders.filter(o => o.status === "ready_for_delivery"), [orders])

  const toggleAllApprovedOrders = () => {
    setSelectedOrders(allApprovedSelected ? [] : approvedQueueIds)
  }

  const deliveredHistory = useMemo(() => {
    const term = search.toLowerCase().trim()
    return orders.filter(o => o.status === "delivered")
      .filter(o => !term || 
        (o.user_name?.toLowerCase().includes(term) || o.id.toString().includes(term))
      )
  }, [orders, search])

  // Actions
  const updateOrderStatus = async (id, status) => {
    if (actionLoading) return

    const actionKey = `order-${id}-${status}`
    const previousOrders = orders
    setActionLoading(actionKey)
    setOrders((current) => current.map((order) => (
      order.id === id
        ? {
            ...order,
            status,
            delivered_at: status === "delivered" ? new Date().toISOString() : order.delivered_at,
          }
        : order
    )))

    try {
      await API.put(`/admin/orders/${id}/status?status=${status}`)
      toast.success(`Order ${status}`)
    } catch (err) {
      setOrders(previousOrders)
      toast.error(getApiErrorMessage(err))
    } finally {
      setActionLoading("")
    }
  }

  // Keep this page's order list in step with an approve/reject made in the payment verification tab,
  // so the Approved Queue is correct without reloading every order.
  const handlePaymentDecided = useCallback((updatedOrder) => {
    if (!updatedOrder?.id) return
    setOrders((current) => (
      current.some((order) => order.id === updatedOrder.id)
        ? current.map((order) => (order.id === updatedOrder.id ? { ...order, ...updatedOrder } : order))
        : [updatedOrder, ...current]
    ))
  }, [])

  const handleCreateBatch = async () => {
    if (batchApiUnavailable) {
      toast.error("Print batch API is not available on this backend. Redeploy Railway with the latest backend and refresh this page.")
      return
    }

    if (selectedOrders.length === 0) {
      toast.error("Select at least one order")
      return
    }
    try {
      setActionLoading("create-batch")
      const response = await API.post("/admin/batches", { order_ids: selectedOrders })
      const createdBatch = response.data
      toast.success("Batch created successfully")
      setBatches((current) => {
        if (!createdBatch?.id || current.some((batch) => batch.id === createdBatch.id)) {
          return current
        }
        return [createdBatch, ...current]
      })
      setOrders((current) =>
        current.map((order) =>
          selectedOrders.includes(order.id)
            ? {
                ...order,
                status: "batched",
                payment_status: "batched",
                batch_ref_id: createdBatch?.id || order.batch_ref_id,
                batch_id: createdBatch?.batch_id || order.batch_id,
              }
            : order
        )
      )
      setSelectedOrders([])
      handleTabChange("batches")
      await fetchData()
    } catch (err) {
      if ([404, 405].includes(err.response?.status)) {
        setBatchApiUnavailable(true)
        toast.error("Print batch API is not available on this backend. Redeploy Railway with the latest backend and refresh this page.")
      } else {
        toast.error(getApiErrorMessage(err))
      }
    } finally {
      setActionLoading("")
    }
  }

  const startBatchPrinting = async (batchId) => {
    try {
      setActionLoading(`batch-print-${batchId}`)
      await API.post(`/admin/batches/${batchId}/start-printing`)
      toast.success("Printing started")
      await fetchData()
      handleTabChange("batches")
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setActionLoading("")
    }
  }

  const markBatchReady = async (batchId) => {
    try {
      setActionLoading(`batch-ready-${batchId}`)
      await API.post(`/admin/batches/${batchId}/ready-for-delivery`)
      toast.success("Batch ready for delivery")
      await fetchData()
      handleTabChange("delivery")
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setActionLoading("")
    }
  }

  const getDownloadFilename = (contentDisposition, fallback) => {
    if (!contentDisposition) return fallback

    const encodedMatch = contentDisposition.match(/filename\*=UTF-8''([^;]+)/i)
    if (encodedMatch?.[1]) {
      return decodeURIComponent(encodedMatch[1].replace(/"/g, ""))
    }

    const filenameMatch = contentDisposition.match(/filename="?([^";]+)"?/i)
    return filenameMatch?.[1] || fallback
  }

  const downloadExcel = async (url, fallbackFilename) => {
    try {
      setActionLoading(fallbackFilename)
      const res = await API.get(url, { responseType: "blob" })
      const contentType = res.headers["content-type"] || ""
      const serverFilename = getDownloadFilename(
        res.headers["content-disposition"],
        fallbackFilename
      )

      if (contentType.includes("application/json")) {
        const errorPayload = JSON.parse(await res.data.text())
        throw new Error(errorPayload.detail || "Export failed")
      }

      const isExcel = contentType.includes("spreadsheetml.sheet")
      const isCsv = contentType.includes("text/csv")
      if (!isExcel && !isCsv) {
        throw new Error("Export returned an unexpected file type")
      }

      const safeFilename = isCsv
        ? serverFilename.replace(/\.xlsx$/i, ".csv")
        : serverFilename.replace(/\.csv$/i, ".xlsx")

      const blobUrl = window.URL.createObjectURL(res.data)
      const link = document.createElement("a")
      link.href = blobUrl
      link.setAttribute("download", safeFilename)
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(blobUrl)
      toast.success("Export downloaded")
    } catch (err) {
      if (err.response?.data instanceof Blob) {
        try {
          const text = await err.response.data.text()
          const payload = JSON.parse(text)
          toast.error(payload.detail || "Export failed")
        } catch {
          toast.error("Export failed")
        }
      } else {
        toast.error(err.message || "Export failed")
      }
    } finally {
      setActionLoading("")
    }
  }

  const sendSupportMessage = async (e) => {
    e.preventDefault()
    if (!newMessage.trim() || !activeThread) return
    try {
      await API.post(`/admin/support-threads/${activeThread.id}/messages`, { message: newMessage })
      setNewMessage("")
      // Refresh messages
      const res = await API.get(`/admin/support-threads/${activeThread.id}/messages`)
      setMessages(res.data || [])
    } catch {
      toast.error("Failed to send message")
    }
  }

  const resetCouponForm = () => {
    setEditingCouponId(null)
    setCouponForm({
      code: "",
      discount_type: "fixed",
      discount_value: "",
      usage_type: "unlimited",
      max_uses: "",
      min_cart_value: "",
      max_cart_value: "",
      status: "active",
    })
  }

  const buildCouponPayload = () => ({
    code: couponForm.code.trim().toUpperCase(),
    discount_type: couponForm.discount_type,
    discount_value: Number(couponForm.discount_value),
    usage_type: couponForm.usage_type,
    max_uses: couponForm.usage_type === "limited" ? Number(couponForm.max_uses) : null,
    min_cart_value: Number(couponForm.min_cart_value || 0),
    max_cart_value: couponForm.max_cart_value === "" ? null : Number(couponForm.max_cart_value),
    status: couponForm.status,
  })

  const saveCoupon = async () => {
    const payload = buildCouponPayload()
    if (!payload.code) return toast.error("Coupon code is required")
    if (!payload.discount_value || payload.discount_value <= 0) return toast.error("Discount value must be greater than zero")
    if (payload.usage_type === "limited" && (!payload.max_uses || payload.max_uses <= 0)) {
      return toast.error("Maximum uses is required")
    }

    try {
      setActionLoading("coupon-save")
      if (editingCouponId) {
        await API.put(`/admin/coupons/${editingCouponId}`, payload)
        toast.success("Coupon updated")
      } else {
        await API.post("/admin/coupons", payload)
        toast.success("Coupon created")
      }
      resetCouponForm()
      await fetchCoupons(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to save coupon"))
    } finally {
      setActionLoading("")
    }
  }

  const startEditCoupon = (coupon) => {
    setEditingCouponId(coupon.id)
    setCouponForm({
      code: coupon.code || "",
      discount_type: coupon.discount_type || "fixed",
      discount_value: String(coupon.discount_value || ""),
      usage_type: coupon.usage_type || "unlimited",
      max_uses: coupon.max_uses ? String(coupon.max_uses) : "",
      min_cart_value: coupon.min_cart_value ? String(coupon.min_cart_value) : "",
      max_cart_value: coupon.max_cart_value ? String(coupon.max_cart_value) : "",
      status: coupon.status === "inactive" ? "inactive" : "active",
    })
  }

  const disableCoupon = async (couponId) => {
    try {
      setActionLoading(`coupon-disable-${couponId}`)
      await API.patch(`/admin/coupons/${couponId}/disable`)
      toast.success("Coupon disabled")
      await fetchCoupons(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to disable coupon"))
    } finally {
      setActionLoading("")
    }
  }

  const deleteCoupon = async (couponId) => {
    if (!window.confirm("Delete this coupon? It will never be usable again.")) return
    try {
      setActionLoading(`coupon-delete-${couponId}`)
      await API.delete(`/admin/coupons/${couponId}`)
      toast.success("Coupon deleted")
      await fetchCoupons(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to delete coupon"))
    } finally {
      setActionLoading("")
    }
  }

  const savePaymentSettings = async () => {
    try {
      setPaymentSettingsSaving(true)
      setPaymentSettingsStatus(null)
      const response = await API.put("/admin/settings/payment", {
        upi_id: paymentSettings.upi_id.trim() || null,
        footer_contact_number: paymentSettings.footer_contact_number,
      })
      setPaymentSettings({
        upi_id: response.data?.upi_id || paymentSettings.upi_id,
        footer_contact_number: response.data?.footer_contact_number || paymentSettings.footer_contact_number,
      })
      setPaymentSettingsLoaded(true)
      await fetchPaymentSettings(true)
      const message = response.data?.message || "Settings updated successfully."
      setPaymentSettingsStatus({ type: "success", message })
      toast.success(message)
    } catch (error) {
      const message = getApiErrorMessage(error, "Unable to update settings. Please try again.")
      setPaymentSettingsStatus({ type: "error", message })
      toast.error(message)
    } finally {
      setPaymentSettingsSaving(false)
    }
  }

  const updatePdfPricingField = (field, value) => {
    setPdfPricing((current) => ({ ...current, [field]: value }))
  }

  const savePdfPricing = async () => {
    const payload = {
      customer_single_rate: Number(pdfPricing.customer_single_rate),
      customer_double_rate: Number(pdfPricing.customer_double_rate),
      customer_additional_charge: Number(pdfPricing.customer_additional_charge),
      vendor_single_rate: pdfPricing.vendor_single_rate === "" ? null : Number(pdfPricing.vendor_single_rate),
      vendor_double_rate: pdfPricing.vendor_double_rate === "" ? null : Number(pdfPricing.vendor_double_rate),
      vendor_additional_charge: pdfPricing.vendor_additional_charge === "" ? null : Number(pdfPricing.vendor_additional_charge),
    }

    if (
      !Number.isFinite(payload.customer_single_rate) ||
      !Number.isFinite(payload.customer_double_rate) ||
      !Number.isFinite(payload.customer_additional_charge) ||
      payload.customer_single_rate < 0 ||
      payload.customer_double_rate < 0 ||
      payload.customer_additional_charge < 0
    ) {
      toast.error("Enter a valid customer price.")
      return
    }
    if (
      [payload.vendor_single_rate, payload.vendor_double_rate, payload.vendor_additional_charge]
        .some((value) => value !== null && (!Number.isFinite(value) || value < 0))
    ) {
      toast.error("Enter a valid vendor cost.")
      return
    }

    try {
      setPdfPricingSaving(true)
      const response = await API.put("/admin/settings/pdf-pricing", payload)
      setPdfPricing({
        customer_single_rate: String(response.data?.customer_single_rate ?? ""),
        customer_double_rate: String(response.data?.customer_double_rate ?? ""),
        customer_additional_charge: String(response.data?.customer_additional_charge ?? ""),
        vendor_single_rate: response.data?.vendor_single_rate == null ? "" : String(response.data.vendor_single_rate),
        vendor_double_rate: response.data?.vendor_double_rate == null ? "" : String(response.data.vendor_double_rate),
        vendor_additional_charge: response.data?.vendor_additional_charge == null ? "" : String(response.data.vendor_additional_charge),
      })
      setPdfPricingLoaded(true)
      setCatalogLoaded(false)
      toast.success(response.data?.message || "Prices updated successfully.")
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to update PDF pricing"))
    } finally {
      setPdfPricingSaving(false)
    }
  }

  const pageTitle = activeTab === "settings"
    ? "Settings"
    : activeTab === "feedback"
      ? "Customer Feedback"
      : activeTab === "faster-delivery"
        ? "Faster Delivery"
        : "Workflow"

  return (
    <div className="min-h-screen pt-20 pb-28 px-4 bg-[#0a0a0a]">
      <div className="max-w-7xl mx-auto">
        {/* Header */}
        <div className="flex flex-col md:flex-row md:items-end justify-between mb-8 gap-4">
          <div>
            <div className="flex items-center gap-2 text-yellow-400 mb-1">
              <ShieldCheck className="w-5 h-5" />
              <span className="text-xs font-bold uppercase tracking-widest">Admin Dashboard</span>
            </div>
            <h1 className="text-3xl font-black text-white">{pageTitle}</h1>
          </div>
          <div className="flex gap-2">
            <button 
              onClick={fetchData}
              className="p-3 rounded-xl bg-white/5 border border-white/10 text-white hover:bg-white/10 transition"
            >
              <RefreshCw className={`w-5 h-5 ${loading ? "animate-spin" : ""}`} />
            </button>
            {activeTab !== "verification" && (
              <div className="relative">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-white/30" />
                <input 
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                  placeholder="Search orders, UTR..."
                  className="pl-10 pr-4 py-2.5 bg-white/5 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50 w-64"
                />
              </div>
            )}
          </div>
        </div>

        {/* Tabs */}
        <div className="flex gap-1 p-1 bg-white/5 border border-white/10 rounded-2xl mb-8 overflow-x-auto no-scrollbar">
          {ADMIN_TABS.map(tab => {
            const Icon = tab.icon
            return (
              <button
                key={tab.id}
                onClick={() => handleTabChange(tab.id)}
                className={`flex items-center gap-2 px-5 py-2.5 rounded-xl text-sm font-bold transition whitespace-nowrap ${
                  activeTab === tab.id 
                    ? "bg-yellow-400 text-black shadow-lg shadow-yellow-400/20" 
                    : "text-white/50 hover:text-white hover:bg-white/5"
                }`}
              >
                <Icon className="w-4 h-4" />
                {tab.label}
              </button>
            )
          })}
        </div>

        {/* Content */}
        <div>
          {loading ? (
            <motion.div 
              key="loading"
              initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
              className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4"
            >
              {[1,2,3,4,5,6].map(i => (
                <div key={i} className="h-40 bg-white/5 rounded-2xl animate-pulse border border-white/10" />
              ))}
            </motion.div>
          ) : (
            <div>

              {activeTab === "referrals" && <ReferralManager />}

              {(activeTab === "approved" || activeTab === "printing") && (
                <div>
                  <div className="mb-6 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                    <label className="flex w-fit cursor-pointer items-center gap-3 rounded-2xl border border-white/10 bg-white/5 px-4 py-3 text-sm font-bold text-white transition hover:border-yellow-400/35">
                      <input
                        ref={selectAllApprovedRef}
                        type="checkbox"
                        checked={allApprovedSelected}
                        disabled={approvedQueue.length === 0}
                        onChange={toggleAllApprovedOrders}
                        className="h-5 w-5 accent-yellow-400"
                      />
                      <span>Select all paid orders</span>
                      <span className="rounded-full bg-white/10 px-2 py-0.5 text-xs text-white/55">
                        {selectedApprovedCount}/{approvedQueue.length}
                      </span>
                    </label>
                    <button
                      onClick={handleCreateBatch}
                      disabled={batchApiUnavailable || selectedOrders.length === 0 || actionLoading === "create-batch"}
                      className="px-6 py-3 bg-yellow-400 text-black font-bold rounded-xl hover:bg-yellow-300 transition disabled:opacity-30 flex items-center gap-2"
                    >
                      <Package className="w-4 h-4" />
                      Create Batch ({selectedOrders.length})
                    </button>
                  </div>
                  {batchApiUnavailable && (
                    <div className="mb-6 rounded-2xl border border-yellow-400/20 bg-yellow-400/10 px-4 py-3 text-sm font-medium text-yellow-100">
                      Print batches are not available from the current backend. Redeploy Railway with the latest backend and refresh this page.
                    </div>
                  )}
                  <div className="grid gap-4">
                    {approvedQueue.length === 0 ? (
                      <div className="p-16 text-center text-white/25 border-2 border-dashed border-white/5 rounded-3xl">
                        <Package className="w-10 h-10 mx-auto mb-3 opacity-20" />
                        No paid orders awaiting batch
                      </div>
                    ) : approvedQueue.map(order => (
                      <div 
                        key={order.id} 
                        onClick={() => setSelectedOrders(prev => prev.includes(order.id) ? prev.filter(id => id !== order.id) : [...prev, order.id])}
                        className={`premium-card border rounded-2xl p-4 cursor-pointer transition ${
                          selectedOrders.includes(order.id) ? "bg-yellow-400/10 border-yellow-400/50" : "bg-white/5 border-white/10 hover:border-white/20"
                        }`}
                      >
                        <div className="flex items-center gap-4">
                          <div className={`w-6 h-6 rounded-lg border-2 flex items-center justify-center transition ${
                            selectedOrders.includes(order.id) ? "bg-yellow-400 border-yellow-400" : "border-white/20"
                          }`}>
                            {selectedOrders.includes(order.id) && <CheckCircle2 className="w-4 h-4 text-black" />}
                          </div>
                          <div className="flex-1 grid grid-cols-2 md:grid-cols-4 gap-4 items-center">
                            <div>
                              <p className="font-bold text-white">{order.user_name}</p>
                              <p className="text-[10px] text-white/40">{formatDate(order.created_at)}</p>
                            </div>
                            <div className="text-white/70 text-sm">
                              {order.items?.length} Items
                            </div>
                            <div className="text-white/50 text-xs">
                              {order.delivery_type} | {order.hostel || order.hostel_name}
                            </div>
                            <div className="text-right font-black text-yellow-400">
                              {formatAmount(order.total_amount)}
                              <p className="text-[10px] font-bold text-green-300">
                                Profit {order.profit == null ? "Not set" : formatAmount(order.profit)}
                              </p>
                            </div>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {activeTab === "batches" && (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
                  {batches.length === 0 ? (
                    <div className="md:col-span-2 lg:col-span-3 p-16 text-center text-white/25 border-2 border-dashed border-white/5 rounded-3xl">
                      <Printer className="w-10 h-10 mx-auto mb-3 opacity-20" />
                      {batchApiUnavailable
                        ? "Print batch API is not available on the current backend"
                        : "No print batches yet"}
                    </div>
                  ) : batches.map(batch => (
                    <div key={batch.id} className="premium-card bg-white/5 border border-white/10 rounded-2xl p-6 hover:border-yellow-400/30 transition relative overflow-hidden group">
                      <div className="absolute top-0 right-0 p-4">
                        {batch.status === "created" && <span className="px-2 py-1 bg-blue-400/10 text-blue-400 text-[10px] font-bold rounded">CREATED</span>}
                        {batch.status === "printing" && <span className="px-2 py-1 bg-yellow-400 text-black text-[10px] font-bold rounded animate-pulse">PRINTING</span>}
                        {batch.status === "ready_for_delivery" && <span className="px-2 py-1 bg-green-400 text-black text-[10px] font-bold rounded">READY</span>}
                      </div>
                      <h3 className="text-xl font-black text-white mb-1">{batch.batch_id}</h3>
                      <p className="text-white/40 text-xs mb-6">Created {formatDate(batch.created_at)}</p>
                      
                      <div className="grid grid-cols-2 gap-4 mb-6">
                        <div className="p-3 bg-white/5 rounded-xl">
                          <p className="text-[10px] text-white/30 uppercase mb-1">Orders</p>
                          <p className="text-lg font-bold text-white">{batch.total_orders}</p>
                        </div>
                        <div className="p-3 bg-white/5 rounded-xl">
                          <p className="text-[10px] text-white/30 uppercase mb-1">Revenue</p>
                          <p className="text-lg font-bold text-yellow-400">{formatAmount(batch.total_revenue)}</p>
                        </div>
                        <div className="p-3 bg-white/5 rounded-xl">
                          <p className="text-[10px] text-white/30 uppercase mb-1">Vendor Cost</p>
                          <p className="text-lg font-bold text-white">{batch.total_vendor_cost == null ? "Not set" : formatAmount(batch.total_vendor_cost)}</p>
                        </div>
                        <div className="p-3 bg-white/5 rounded-xl">
                          <p className="text-[10px] text-white/30 uppercase mb-1">Profit</p>
                          <p className="text-lg font-bold text-green-300">{batch.total_profit == null ? "Not set" : formatAmount(batch.total_profit)}</p>
                        </div>
                      </div>

                      <div className="flex flex-col gap-2">
                        <button 
                          onClick={() => downloadExcel(`/admin/batches/${batch.id}/printing-excel`, `${batch.batch_id}-print.xlsx`)}
                          className="w-full py-2.5 bg-white/5 border border-white/10 text-white text-sm font-bold rounded-xl hover:bg-white/10 transition flex items-center justify-center gap-2"
                        >
                          <Printer className="w-4 h-4" />
                          Download Print Excel
                        </button>
                        <button 
                          onClick={() => downloadExcel(`/admin/batches/${batch.id}/delivery-excel`, `${batch.batch_id}-delivery.xlsx`)}
                          className="w-full py-2.5 bg-white/5 border border-white/10 text-white text-sm font-bold rounded-xl hover:bg-white/10 transition flex items-center justify-center gap-2"
                        >
                          <Truck className="w-4 h-4" />
                          Download Delivery Excel
                        </button>
                        
                        {batch.status === "created" && (
                          <button 
                            onClick={() => startBatchPrinting(batch.id)}
                            className="w-full py-3 bg-yellow-400 text-black font-bold rounded-xl mt-2 hover:bg-yellow-300 transition"
                          >
                            Start Printing
                          </button>
                        )}
                        {batch.status === "printing" && (
                          <button 
                            onClick={() => markBatchReady(batch.id)}
                            className="w-full py-3 bg-green-500 text-black font-bold rounded-xl mt-2 hover:bg-green-400 transition"
                          >
                            Mark Ready for Delivery
                          </button>
                        )}
                        
                        <button 
                          onClick={() => setSelectedBatch(batch.id)}
                          className="w-full py-2 text-white/40 hover:text-white text-xs transition mt-2"
                        >
                          View Consolidated Details
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {activeTab === "catalog" && (
                <BookCatalogManager
                  books={catalogBooks}
                  loading={catalogLoading}
                  query={search}
                  onRefresh={fetchCatalogBooks}
                />
              )}

              {activeTab === "coupons" && (
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
                  <div className="lg:col-span-1">
                    <div className="premium-card bg-white/5 border border-white/10 rounded-2xl p-6 sticky top-24">
                      <div className="flex items-center gap-2 mb-6">
                        <TicketPercent className="w-5 h-5 text-yellow-400" />
                        <h3 className="text-xl font-bold text-white">{editingCouponId ? "Edit Coupon" : "Create Coupon"}</h3>
                      </div>
                      <div className="space-y-4">
                        <label className="block">
                          <span className="text-[10px] uppercase text-white/40 font-bold ml-1">Coupon Code</span>
                          <input
                            value={couponForm.code}
                            onChange={e => setCouponForm(prev => ({ ...prev, code: e.target.value.toUpperCase() }))}
                            placeholder="WELCOME50"
                            className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                          />
                        </label>

                        <div className="grid grid-cols-2 gap-3">
                          <label>
                            <span className="text-[10px] uppercase text-white/40 font-bold ml-1">Discount Type</span>
                            <select
                              value={couponForm.discount_type}
                              onChange={e => setCouponForm(prev => ({ ...prev, discount_type: e.target.value }))}
                              className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                            >
                              <option value="fixed" className="bg-black">Fixed Amount</option>
                              <option value="percentage" className="bg-black">Percentage</option>
                            </select>
                          </label>
                          <label>
                            <span className="text-[10px] uppercase text-white/40 font-bold ml-1">Discount Value</span>
                            <input
                              value={couponForm.discount_value}
                              onChange={e => setCouponForm(prev => ({ ...prev, discount_value: e.target.value }))}
                              inputMode="decimal"
                              placeholder={couponForm.discount_type === "fixed" ? "50" : "10"}
                              className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                            />
                          </label>
                        </div>

                        <div className="grid grid-cols-2 gap-2">
                          {[
                            ["unlimited", "Unlimited Users"],
                            ["limited", "Limited Users"],
                          ].map(([value, label]) => (
                            <button
                              key={value}
                              type="button"
                              onClick={() => setCouponForm(prev => ({ ...prev, usage_type: value }))}
                              className={`rounded-xl border px-3 py-3 text-sm font-bold transition ${
                                couponForm.usage_type === value
                                  ? "border-yellow-400 bg-yellow-400 text-black"
                                  : "border-white/10 bg-white/5 text-white/60 hover:text-white"
                              }`}
                            >
                              {label}
                            </button>
                          ))}
                        </div>

                        {couponForm.usage_type === "limited" && (
                          <label className="block">
                            <span className="text-[10px] uppercase text-white/40 font-bold ml-1">Maximum Uses</span>
                            <input
                              value={couponForm.max_uses}
                              onChange={e => setCouponForm(prev => ({ ...prev, max_uses: e.target.value.replace(/\D/g, "") }))}
                              inputMode="numeric"
                              placeholder="100 users"
                              className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                            />
                          </label>
                        )}

                        <div className="grid grid-cols-2 gap-3">
                          <label>
                            <span className="text-[10px] uppercase text-white/40 font-bold ml-1">Minimum Cart</span>
                            <input
                              value={couponForm.min_cart_value}
                              onChange={e => setCouponForm(prev => ({ ...prev, min_cart_value: e.target.value }))}
                              inputMode="decimal"
                              placeholder="300"
                              className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                            />
                          </label>
                          <label>
                            <span className="text-[10px] uppercase text-white/40 font-bold ml-1">Maximum Cart</span>
                            <input
                              value={couponForm.max_cart_value}
                              onChange={e => setCouponForm(prev => ({ ...prev, max_cart_value: e.target.value }))}
                              inputMode="decimal"
                              placeholder="Optional"
                              className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                            />
                          </label>
                        </div>

                        <select
                          value={couponForm.status}
                          onChange={e => setCouponForm(prev => ({ ...prev, status: e.target.value }))}
                          className="w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                        >
                          <option value="active" className="bg-black">Active</option>
                          <option value="inactive" className="bg-black">Inactive</option>
                        </select>

                        <div className="flex gap-2 pt-2">
                          <button
                            onClick={saveCoupon}
                            disabled={actionLoading === "coupon-save"}
                            className="flex-1 py-3 bg-yellow-400 text-black font-bold rounded-xl hover:bg-yellow-300 transition disabled:opacity-60"
                          >
                            {actionLoading === "coupon-save" ? "Saving..." : editingCouponId ? "Save Changes" : "Create Coupon"}
                          </button>
                          {editingCouponId && (
                            <button onClick={resetCouponForm} className="px-4 py-3 bg-white/10 text-white rounded-xl">
                              Cancel
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>

                  <div className="lg:col-span-2 space-y-4">
                    {couponsLoading ? (
                      [1, 2, 3].map(item => <div key={item} className="h-36 bg-white/5 rounded-2xl animate-pulse border border-white/10" />)
                    ) : coupons.length === 0 ? (
                      <div className="p-16 text-center text-white/25 border-2 border-dashed border-white/5 rounded-3xl">
                        <TicketPercent className="w-12 h-12 mx-auto mb-4 opacity-10" />
                        No coupons created yet
                      </div>
                    ) : coupons.map(coupon => (
                      <div key={coupon.id} className="premium-card bg-white/5 border border-white/10 rounded-2xl p-5">
                        <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
                          <div>
                            <div className="flex flex-wrap items-center gap-2">
                              <h4 className="text-xl font-black text-white">{coupon.code}</h4>
                              <span className={`text-[10px] font-black px-2 py-1 rounded ${
                                coupon.status === "active" ? "bg-green-400/15 text-green-300" :
                                coupon.status === "inactive" ? "bg-white/10 text-white/45" :
                                coupon.status === "expired" ? "bg-orange-400/15 text-orange-300" :
                                "bg-red-400/15 text-red-300"
                              }`}>
                                {coupon.status?.toUpperCase()}
                              </span>
                            </div>
                            <p className="mt-1 text-sm text-white/45">
                              {coupon.discount_type === "percentage" ? `${coupon.discount_value}% off` : `${formatAmount(coupon.discount_value)} off`}
                              {coupon.min_cart_value ? ` on cart above ${formatAmount(coupon.min_cart_value)}` : ""}
                              {coupon.max_cart_value ? ` up to ${formatAmount(coupon.max_cart_value)}` : ""}
                            </p>
                          </div>
                          <div className="flex gap-2">
                            <button onClick={() => startEditCoupon(coupon)} className="px-3 py-2 bg-white/10 text-white text-xs font-bold rounded-lg hover:bg-white/20 transition">
                              Edit
                            </button>
                            <button onClick={() => disableCoupon(coupon.id)} disabled={coupon.status !== "active"} className="px-3 py-2 bg-white/5 text-white/60 text-xs font-bold rounded-lg hover:bg-white/10 transition disabled:opacity-30">
                              Disable
                            </button>
                            <button onClick={() => deleteCoupon(coupon.id)} className="p-2 bg-red-400/10 text-red-400 rounded-lg hover:bg-red-400 hover:text-black transition">
                              <Trash2 className="w-4 h-4" />
                            </button>
                          </div>
                        </div>

                        <div className="mt-5 grid grid-cols-2 md:grid-cols-4 gap-3">
                          <div className="rounded-xl bg-black/25 border border-white/10 p-3">
                            <p className="text-[10px] uppercase text-white/30 font-bold">Total Uses</p>
                            <p className="mt-1 text-lg font-black text-white">{coupon.total_uses || 0}</p>
                          </div>
                          <div className="rounded-xl bg-black/25 border border-white/10 p-3">
                            <p className="text-[10px] uppercase text-white/30 font-bold">Remaining Uses</p>
                            <p className="mt-1 text-lg font-black text-white">{coupon.usage_type === "unlimited" ? "Unlimited" : coupon.remaining_uses}</p>
                          </div>
                          <div className="rounded-xl bg-black/25 border border-white/10 p-3">
                            <p className="text-[10px] uppercase text-white/30 font-bold">Revenue Generated</p>
                            <p className="mt-1 text-lg font-black text-yellow-400">{formatAmount(coupon.revenue_generated)}</p>
                          </div>
                          <div className="rounded-xl bg-black/25 border border-white/10 p-3">
                            <p className="text-[10px] uppercase text-white/30 font-bold">Discount Given</p>
                            <p className="mt-1 text-lg font-black text-green-300">{formatAmount(coupon.total_discount_given)}</p>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {activeTab === "settings" && (
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
                  <div className="lg:col-span-1">
                    <div className="premium-card bg-white/5 border border-white/10 rounded-2xl p-6 sticky top-24">
                      <div className="flex items-center gap-2 mb-6">
                        <CreditCard className="w-5 h-5 text-yellow-400" />
                        <h3 className="text-xl font-bold text-white">Settings</h3>
                      </div>

                      <div className="space-y-4">
                        <section className="rounded-xl border border-white/10 bg-black/20 p-4">
                          <h4 className="font-semibold text-white">Business Contact Information</h4>
                          <p className="mt-1 text-sm text-white/45">This number is shown in the website footer and on the Contact page.</p>
                          <label className="mt-4 block">
                            <span className="text-[10px] uppercase text-white/40 font-bold ml-1">Business Contact Number</span>
                            <input
                              value={paymentSettings.footer_contact_number}
                              onChange={(event) => setPaymentSettings((current) => ({ ...current, footer_contact_number: event.target.value }))}
                              inputMode="numeric"
                              maxLength={10}
                              placeholder="9966030017"
                              className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                            />
                          </label>
                        </section>
                        <label className="block">
                          <span className="text-[10px] uppercase text-white/40 font-bold ml-1">UPI ID / VPA</span>
                          <input
                            value={paymentSettings.upi_id}
                            onChange={(event) => setPaymentSettings((current) => ({ ...current, upi_id: event.target.value }))}
                            placeholder="name@bank"
                            className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                          />
                        </label>

                        <button
                          onClick={savePaymentSettings}
                          disabled={paymentSettingsSaving || paymentSettingsLoading}
                          className="w-full py-3 bg-yellow-400 text-black font-bold rounded-xl hover:bg-yellow-300 transition disabled:opacity-60"
                        >
                          {paymentSettingsSaving ? "Saving..." : "Save Settings"}
                        </button>
                        {paymentSettingsStatus && <p className={`rounded-lg border px-3 py-2 text-sm ${paymentSettingsStatus.type === "success" ? "border-green-400/35 bg-green-400/10 text-green-300" : "border-red-400/35 bg-red-400/10 text-red-300"}`}>{paymentSettingsStatus.message}</p>}
                      </div>
                    </div>
                  </div>

                  <div className="lg:col-span-2">
                    <div className="premium-card bg-white/5 border border-white/10 rounded-2xl p-6">
                      <p className="text-xs font-bold uppercase tracking-widest text-white/35">Current active UPI</p>
                      <p className="mt-3 break-all text-2xl font-black text-yellow-400">
                        {paymentSettingsLoading ? "Loading..." : paymentSettings.upi_id || "Not configured"}
                      </p>
                      <p className="mt-3 text-sm text-white/45">
                        New checkout sessions use this UPI ID for the displayed payment address, QR code, and UPI payment link.
                      </p>
                    </div>
                  </div>
                </div>
              )}
              {activeTab === "faster-delivery" && (
                <div className="space-y-5">
                  <div className="flex gap-2 rounded-xl border border-white/10 bg-white/5 p-1"><button type="button" onClick={() => setPriorityTab("pricing")} className={`rounded-lg px-4 py-2 text-sm font-semibold ${priorityTab === "pricing" ? "bg-yellow-400 text-black" : "text-white/60"}`}>Delivery Pricing</button><button type="button" onClick={() => setPriorityTab("orders")} className={`rounded-lg px-4 py-2 text-sm font-semibold ${priorityTab === "orders" ? "bg-yellow-400 text-black" : "text-white/60"}`}>Priority Delivery Orders ({priorityOrders.length})</button></div>
                  {deliveryConfigLoading && <div className="h-40 animate-pulse rounded-2xl border border-white/10 bg-white/5" />}
                  {!deliveryConfigLoading && priorityTab === "pricing" && deliveryConfig && <div className="grid gap-4 lg:grid-cols-3">{[["standard", "Standard Delivery"], ["faster", "Faster Delivery"], ["fastest", "Fastest Delivery"]].map(([speed, title]) => <div key={speed} className="premium-card rounded-2xl border border-white/10 bg-white/5 p-5"><h3 className="font-bold text-white">{title}</h3><label className="mt-4 block text-xs text-white/55">Price per book<input type="number" min="0" disabled={speed === "standard"} value={deliveryConfig[speed].price} onChange={(event) => setDeliveryConfig((current) => ({ ...current, [speed]: { ...current[speed], price: event.target.value } }))} className="mt-1 w-full rounded-lg border border-white/10 bg-black/30 p-3 text-white disabled:opacity-50" /></label><label className="mt-3 block text-xs text-white/55">Estimated delivery<input value={deliveryConfig[speed].estimated} onChange={(event) => setDeliveryConfig((current) => ({ ...current, [speed]: { ...current[speed], estimated: event.target.value } }))} className="mt-1 w-full rounded-lg border border-white/10 bg-black/30 p-3 text-white" /></label>{speed !== "standard" && <label className="mt-3 flex items-center gap-2 text-sm text-white/70"><input type="checkbox" checked={deliveryConfig[speed].enabled} onChange={(event) => setDeliveryConfig((current) => ({ ...current, [speed]: { ...current[speed], enabled: event.target.checked } }))} />Enabled</label>}</div>)}</div>}
                  {!deliveryConfigLoading && priorityTab === "pricing" && deliveryConfig && <button type="button" onClick={saveDeliveryConfig} disabled={deliveryConfigSaving} className="rounded-xl bg-yellow-400 px-5 py-3 font-bold text-black disabled:opacity-60">{deliveryConfigSaving ? "Saving..." : "Save Changes"}</button>}
                  {!deliveryConfigLoading && priorityTab === "orders" && <><div className="flex flex-wrap gap-3"><select value={prioritySpeedFilter} onChange={(event) => setPrioritySpeedFilter(event.target.value)} className="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white"><option value="all">All delivery speeds</option><option value="faster">Faster</option><option value="fastest">Fastest</option></select><select value={priorityStatusFilter} onChange={(event) => setPriorityStatusFilter(event.target.value)} className="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white"><option value="all">All fulfilment stages</option><option value="pending">Pending</option><option value="processing">Processing</option><option value="ready_for_dispatch">Ready for dispatch</option><option value="dispatched">Dispatched</option><option value="delivered">Delivered</option></select></div><div className="overflow-x-auto rounded-2xl border border-white/10">{filteredPriorityOrders.length === 0 ? <p className="p-10 text-center text-white/45">No paid priority delivery orders match these filters.</p> : <table className="w-full min-w-[840px] text-left text-sm"><thead className="bg-white/5 text-xs text-white/45"><tr><th className="p-3">Order</th><th className="p-3">Customer</th><th className="p-3">Payment</th><th className="p-3">Priority books</th><th className="p-3">Extra charge</th><th className="p-3">Fulfilment</th></tr></thead><tbody>{filteredPriorityOrders.map((order) => <tr key={order.id} className="border-t border-white/10"><td className="p-3 font-semibold text-white">BP{order.id}</td><td className="p-3 text-white/70">{order.user_name}<br /><span className="text-xs text-white/40">{order.contact_number}</span></td><td className="p-3 text-white/70">{order.payment_status}</td><td className="p-3 text-yellow-300">{order.priority_book_count} • {order.priority_speeds.join(", ")}</td><td className="p-3 text-yellow-300">₹{Math.round(order.delivery_upgrade_total || 0)}</td><td className="p-3"><select value={order.priority_fulfilment_status || "pending"} disabled={priorityActionLoading === String(order.id)} onChange={(event) => updatePriorityStatus(order, event.target.value)} className="rounded-lg border border-white/10 bg-black/30 px-2 py-1.5 text-xs text-white disabled:opacity-60"><option value="pending">Pending</option><option value="processing">Processing</option><option value="ready_for_dispatch">Ready for dispatch</option><option value="dispatched">Dispatched</option><option value="delivered">Delivered</option></select></td></tr>)}</tbody></table>}</div></>}
                </div>
              )}
              {activeTab === "prices" && (
                <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-8">
                  <div className="premium-card bg-white/5 border border-white/10 rounded-2xl p-6">
                    <div className="mb-6 flex items-center gap-2">
                      <Hash className="w-5 h-5 text-yellow-400" />
                      <h3 className="text-xl font-bold text-white">Prices</h3>
                    </div>
                    <p className="text-xs font-bold uppercase tracking-widest text-white/35">Customer Selling Price</p>
                    <div className="mt-5 space-y-4">
                      {[
                        ["customer_single_rate", "Cost per page single side"],
                        ["customer_double_rate", "Cost per page double side"],
                        ["customer_additional_charge", "Additional charge"],
                      ].map(([field, label]) => (
                        <label key={field} className="block">
                          <span className="text-[10px] uppercase text-white/40 font-bold ml-1">{label}</span>
                          <input
                            type="number"
                            min="0"
                            step="0.01"
                            value={pdfPricing[field]}
                            onChange={(event) => updatePdfPricingField(field, event.target.value)}
                            disabled={pdfPricingLoading}
                            className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                          />
                        </label>
                      ))}
                    </div>
                  </div>

                  <div className="premium-card bg-white/5 border border-white/10 rounded-2xl p-6">
                    <div className="mb-6 flex items-center gap-2">
                      <Printer className="w-5 h-5 text-white/45" />
                      <h3 className="text-xl font-bold text-white">Vendor Cost</h3>
                    </div>
                    <p className="text-xs font-bold uppercase tracking-widest text-white/35">Actual Vendor Cost</p>
                    <div className="mt-5 space-y-4">
                      {[
                        ["vendor_single_rate", "Cost per page single side"],
                        ["vendor_double_rate", "Cost per page double side"],
                        ["vendor_additional_charge", "Additional charge"],
                      ].map(([field, label]) => (
                        <label key={field} className="block">
                          <span className="text-[10px] uppercase text-white/40 font-bold ml-1">{label}</span>
                          <input
                            type="number"
                            min="0"
                            step="0.01"
                            value={pdfPricing[field]}
                            onChange={(event) => updatePdfPricingField(field, event.target.value)}
                            disabled={pdfPricingLoading}
                            placeholder="Optional"
                            className="mt-1 w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                          />
                        </label>
                      ))}
                    </div>
                    <button
                      onClick={savePdfPricing}
                      disabled={pdfPricingSaving || pdfPricingLoading}
                      className="mt-6 w-full py-3 bg-yellow-400 text-black font-bold rounded-xl hover:bg-yellow-300 transition disabled:opacity-60"
                    >
                      {pdfPricingSaving ? "Updating..." : "Update Prices"}
                    </button>
                  </div>
                </div>
              )}
              {activeTab === "delivery" && (
                <DeliveryQueue
                  orders={readyForDelivery}
                  actionLoading={actionLoading}
                  getLoadingKey={(order) => `order-${order.id}-delivered`}
                  onMarkDelivered={(order) => updateOrderStatus(order.id, "delivered")}
                />
              )}
              {activeTab === "feedback" && (
                <div className="space-y-5">
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <h3 className="text-xl font-bold text-white">Customer Feedback</h3>
                      <p className="mt-1 text-sm text-white/45">Ratings and comments submitted by customers after delivery.</p>
                    </div>
                    <button type="button" onClick={() => fetchFeedback(true)} disabled={feedbackLoading} className="rounded-lg border border-white/15 px-3 py-2 text-sm text-white/75 transition hover:border-yellow-400/50 hover:text-white disabled:opacity-50">
                      {feedbackLoading ? "Refreshing..." : "Refresh"}
                    </button>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-3">
                    <div className="premium-card rounded-xl border border-white/10 bg-white/5 p-4"><p className="text-xs text-white/45">Average rating</p><p className="mt-1 text-2xl font-black text-yellow-400">{feedbackSummary.average} / 5</p></div>
                    <div className="premium-card rounded-xl border border-white/10 bg-white/5 p-4"><p className="text-xs text-white/45">Total feedback</p><p className="mt-1 text-2xl font-black text-white">{feedbackSummary.total}</p></div>
                    <div className="premium-card rounded-xl border border-white/10 bg-white/5 p-4"><p className="text-xs text-white/45">Five-star ratings</p><p className="mt-1 text-2xl font-black text-white">{feedbackSummary.distribution?.["5"] || 0}</p></div>
                  </div>
                  <div className="overflow-x-auto rounded-xl border border-white/10">
                    {feedbackLoading && <p className="p-8 text-center text-white/45">Loading feedback...</p>}
                    {!feedbackLoading && feedbackError && <div className="p-8 text-center"><p className="text-sm text-red-300">{feedbackError}</p><button type="button" onClick={() => fetchFeedback(true)} className="mt-3 text-sm font-semibold text-yellow-400">Try again</button></div>}
                    {!feedbackLoading && !feedbackError && feedback.length > 0 && <table className="w-full min-w-[820px] text-left text-sm"><thead className="bg-white/5 text-xs text-white/45"><tr><th className="p-3">Order</th><th className="p-3">Customer</th><th className="p-3">Rating</th><th className="p-3">Category</th><th className="p-3">Comment</th><th className="p-3">Date</th><th className="p-3">Status</th></tr></thead><tbody>{feedback.map((item) => <tr key={item.id} className="border-t border-white/10"><td className="p-3 text-white">{item.order_ref}</td><td className="p-3 text-white/70">{item.username || "—"}</td><td className="p-3 text-yellow-400">{"★".repeat(item.rating)}{"☆".repeat(5 - item.rating)}</td><td className="p-3 text-white/70">{item.category || "—"}</td><td className="max-w-xs p-3 text-white/70">{item.comment || "—"}</td><td className="p-3 text-white/50">{formatDate(item.created_at)}</td><td className="p-3 text-white/70">{item.status}</td></tr>)}</tbody></table>}
                    {!feedbackLoading && !feedbackError && feedbackLoaded && feedback.length === 0 && <p className="p-8 text-center text-white/45">No feedback submitted yet.</p>}
                  </div>
                </div>
              )}
              {activeTab === "history" && (
                <div className="grid gap-3">
                  {deliveredHistory.map(order => (
                    <div key={order.id} className="premium-card bg-white/5 border border-white/5 rounded-xl p-4 flex items-center justify-between opacity-60 hover:opacity-100 transition">
                      <div className="flex items-center gap-4">
                        <div className="w-10 h-10 rounded-full bg-white/5 flex items-center justify-center">
                          <CheckCircle2 className="w-5 h-5 text-green-400" />
                        </div>
                        <div>
                          <p className="font-bold text-white">{order.user_name}</p>
                          <p className="text-[10px] text-white/30">{formatDate(order.delivered_at)} • ID #{order.id}</p>
                        </div>
                      </div>
                      <div className="text-right">
                        <p className="font-black text-white">{formatAmount(order.total_amount)}</p>
                        <p className="text-[10px] text-white/30">{order.batch_id || "Direct Delivery"}</p>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {activeTab === "support" && (
                <div className="h-[600px] flex gap-4">
                  {/* Thread List */}
                  <div className="w-1/3 bg-white/5 border border-white/10 rounded-2xl overflow-hidden flex flex-col">
                    <div className="p-4 border-b border-white/10 bg-white/5">
                      <h3 className="font-bold text-white">Conversations</h3>
                    </div>
                    <div className="flex-1 overflow-y-auto no-scrollbar">
                      {supportThreads.map(thread => (
                        <div 
                          key={thread.id}
                          onClick={() => setActiveThread(thread)}
                          className={`p-4 cursor-pointer border-b border-white/5 transition ${
                            activeThread?.id === thread.id ? "bg-yellow-400/10" : "hover:bg-white/5"
                          }`}
                        >
                          <div className="flex items-center justify-between mb-1">
                            <span className="font-bold text-white text-sm">{thread.username}</span>
                            <span className={`w-2 h-2 rounded-full ${thread.status === "open" ? "bg-green-400" : "bg-white/20"}`} />
                          </div>
                          <p className="text-[10px] text-white/40 truncate">Last active: {formatDate(thread.updated_at)}</p>
                        </div>
                      ))}
                    </div>
                  </div>
                  
                  {/* Chat Area */}
                  <div className="flex-1 bg-white/5 border border-white/10 rounded-2xl overflow-hidden flex flex-col">
                    {activeThread ? (
                      <>
                        <div className="p-4 border-b border-white/10 bg-white/5 flex items-center justify-between">
                          <div className="flex items-center gap-3">
                            <div className="w-8 h-8 rounded-full bg-yellow-400/20 flex items-center justify-center text-yellow-400 font-bold">
                              {activeThread.username?.charAt(0).toUpperCase() || "U"}
                            </div>
                            <span className="font-bold text-white">{activeThread.username || "User"}</span>
                          </div>
                          <button 
                            onClick={() => setActiveThread(null)}
                            className="text-xs text-white/40 hover:text-white"
                          >
                            Close Chat
                          </button>
                        </div>
                        <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3 no-scrollbar bg-black/20">
                          {messages.map(m => (
                            <div 
                              key={m.id}
                              className={`max-w-[80%] p-3 rounded-2xl text-sm ${
                                m.sender_role === "admin" 
                                  ? "bg-yellow-400 text-black self-end rounded-tr-none" 
                                  : "bg-white/10 text-white self-start rounded-tl-none"
                              }`}
                            >
                              {m.message}
                              <p className={`text-[8px] mt-1 ${m.sender_role === "admin" ? "text-black/50" : "text-white/30"}`}>
                                {formatDate(m.created_at)}
                              </p>
                            </div>
                          ))}
                          <div ref={messagesEndRef} />
                        </div>
                        <form onSubmit={sendSupportMessage} className="p-4 border-t border-white/10 bg-white/5 flex gap-2">
                          <input 
                            value={newMessage}
                            onChange={e => setNewMessage(e.target.value)}
                            placeholder="Type your message..."
                            className="flex-1 bg-black/40 border border-white/10 rounded-xl px-4 py-2 text-white outline-none focus:border-yellow-400/50"
                          />
                          <button 
                            type="submit"
                            className="p-2 bg-yellow-400 text-black rounded-xl hover:bg-yellow-300 transition"
                          >
                            <ArrowRight className="w-5 h-5" />
                          </button>
                        </form>
                      </>
                    ) : (
                      <div className="flex-1 flex flex-col items-center justify-center text-white/20">
                        <MessageSquare className="w-12 h-12 mb-4 opacity-5" />
                        <p>Select a thread to start chatting</p>
                      </div>
                    )}
                  </div>
                </div>
              )}

              {activeTab === "banners" && (
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
                  <div className="lg:col-span-1">
                    <div className="premium-card bg-white/5 border border-white/10 rounded-2xl p-6 sticky top-24">
                      <h3 className="text-xl font-bold text-white mb-6">
                        {editingBannerId ? "Edit Banner" : "Create New Banner"}
                      </h3>
                      <div className="space-y-4">
                        <div>
                          <label className="text-[10px] uppercase text-white/40 font-bold ml-1">Banner Image</label>
                          <input 
                            type="file" 
                            onChange={e => setBannerForm(prev => ({ ...prev, image: e.target.files[0] }))}
                            className="w-full mt-1 p-2 bg-black/40 border border-white/10 rounded-xl text-white text-xs"
                          />
                        </div>
                        <input 
                          value={bannerForm.title}
                          onChange={e => setBannerForm(prev => ({ ...prev, title: e.target.value }))}
                          placeholder="Title"
                          className="w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                        />
                        <input 
                          value={bannerForm.subtitle}
                          onChange={e => setBannerForm(prev => ({ ...prev, subtitle: e.target.value }))}
                          placeholder="Subtitle"
                          className="w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                        />
                        <input 
                          value={bannerForm.link}
                          onChange={e => setBannerForm(prev => ({ ...prev, link: e.target.value }))}
                          placeholder="Redirect Link (Optional) - e.g. /refer-and-earn"
                          className="w-full p-3 bg-black/40 border border-white/10 rounded-xl text-white outline-none focus:border-yellow-400/50"
                        />
                        <div className="flex gap-4">
                          <label className="flex items-center gap-2 cursor-pointer group">
                            <input 
                              type="checkbox" 
                              checked={bannerForm.clickable} 
                              onChange={e => setBannerForm(prev => ({ ...prev, clickable: e.target.checked }))}
                              className="w-4 h-4 rounded border-white/10 bg-black/40 text-yellow-400"
                            />
                            <span className="text-xs text-white/60 group-hover:text-white transition">Clickable</span>
                          </label>
                          <label className="flex items-center gap-2 cursor-pointer group">
                            <input 
                              type="checkbox" 
                              checked={bannerForm.active} 
                              onChange={e => setBannerForm(prev => ({ ...prev, active: e.target.checked }))}
                              className="w-4 h-4 rounded border-white/10 bg-black/40 text-yellow-400"
                            />
                            <span className="text-xs text-white/60 group-hover:text-white transition">Active</span>
                          </label>
                        </div>
                        <div className="flex gap-2 pt-4">
                          <button 
                            onClick={async () => {
                              try {
                                const fd = new FormData()
                                if (bannerForm.image) fd.append("image", bannerForm.image)
                                fd.append("title", bannerForm.title)
                                fd.append("subtitle", bannerForm.subtitle)
                                fd.append("link", bannerForm.link)
                                fd.append("clickable", String(bannerForm.clickable))
                                fd.append("active", String(bannerForm.active))
                                
                                setActionLoading("banner-save")
                                if (editingBannerId) {
                                  await API.put(`/admin/banners/${editingBannerId}`, fd)
                                  toast.success("Banner updated")
                                } else {
                                  await API.post("/admin/banners", fd)
                                  toast.success("Banner created")
                                }
                                setEditingBannerId(null)
                                setBannerForm({ title: "", subtitle: "", link: "", clickable: false, active: true, image: null })
                                fetchBanners(true)
                              } catch (err) {
                                toast.error(getApiErrorMessage(err))
                              } finally {
                                setActionLoading("")
                              }
                            }}
                            className="flex-1 py-3 bg-yellow-400 text-black font-bold rounded-xl hover:bg-yellow-300 transition"
                          >
                            {editingBannerId ? "Save Changes" : "Create Banner"}
                          </button>
                          {editingBannerId && (
                            <button 
                              onClick={() => {
                                setEditingBannerId(null)
                                setBannerForm({ title: "", subtitle: "", link: "", clickable: false, active: true, image: null })
                              }}
                              className="p-3 bg-white/10 text-white rounded-xl"
                            >
                              Cancel
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                  <div className="lg:col-span-2 space-y-4">
                    {banners.map(banner => (
                      <div key={banner.id} className="premium-card bg-white/5 border border-white/10 rounded-2xl p-4 flex gap-4 items-center">
                        <img 
                          src={banner.image_url?.startsWith("http") ? banner.image_url : `${API_BASE_URL}${banner.image_url || ""}`} 
                          className="w-32 h-20 object-cover rounded-xl border border-white/10 bg-white/5"
                          alt="Banner"
                          onError={(e) => { e.target.src = "https://via.placeholder.com/400x200?text=Banner+Image" }}
                        />
                        <div className="flex-1 min-w-0">
                          <h4 className="font-bold text-white truncate">{banner.title}</h4>
                          <p className="text-xs text-white/40 truncate">{banner.subtitle}</p>
                          <div className="flex gap-2 mt-2">
                            <span className={`text-[8px] font-bold px-1.5 py-0.5 rounded ${banner.active ? "bg-green-400/20 text-green-400" : "bg-white/10 text-white/40"}`}>
                              {banner.active ? "ACTIVE" : "INACTIVE"}
                            </span>
                            {banner.clickable && <span className="text-[8px] font-bold px-1.5 py-0.5 bg-blue-400/20 text-blue-400 rounded">CLICKABLE</span>}
                          </div>
                        </div>
                        <div className="flex gap-2">
                          <button 
                            onClick={() => {
                              setEditingBannerId(banner.id)
                              setBannerForm({
                                title: banner.title || "",
                                subtitle: banner.subtitle || "",
                                link: banner.link || "",
                                clickable: banner.clickable,
                                active: banner.active,
                                image: null
                              })
                            }}
                            className="p-2 bg-white/5 border border-white/10 text-white rounded-lg hover:bg-white/10"
                          >
                            <ArrowRight className="w-4 h-4" />
                          </button>
                          <button 
                            onClick={async () => {
                              if (!window.confirm("Delete banner?")) return
                              try {
                                await API.delete(`/admin/banners/${banner.id}`)
                                toast.success("Banner deleted")
                                fetchBanners(true)
                              } catch {
                                toast.error("Failed to delete")
                              }
                            }}
                            className="p-2 bg-red-400/10 text-red-400 rounded-lg hover:bg-red-400 hover:text-black transition"
                          >
                            <Trash2 className="w-4 h-4" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

      </div>

      {/* Batch Detail Modal */}
      {selectedBatch && (
        <BatchDetailModal 
          batchId={selectedBatch} 
          onClose={() => setSelectedBatch(null)} 
        />
      )}

      <style>{`
        .no-scrollbar::-webkit-scrollbar { display: none; }
        .no-scrollbar { -ms-overflow-style: none; scrollbar-width: none; }
        .thin-scrollbar::-webkit-scrollbar { width: 4px; }
        .thin-scrollbar::-webkit-scrollbar-track { background: transparent; }
        .thin-scrollbar::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.1); border-radius: 10px; }
      `}</style>
    </div>
  )
}

function BatchDetailModal({ batchId, onClose }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    const fetch = async () => {
      try {
        const res = await API.get(`/admin/batches/${batchId}`)
        setData(res.data)
      } catch {
        toast.error("Failed to load batch details")
      } finally {
        setLoading(false)
      }
    }
    fetch()
  }, [batchId])

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center p-4">
      <motion.div 
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
        onClick={onClose}
        className="absolute inset-0 bg-black/80 backdrop-blur-sm" 
      />
      <motion.div 
        initial={{ opacity: 0, scale: 0.95, y: 20 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        className="relative w-full max-w-4xl bg-[#111] border border-white/10 rounded-3xl overflow-hidden shadow-2xl"
      >
        <div className="p-6 border-b border-white/10 flex items-center justify-between bg-white/5">
          <div>
            <h2 className="text-2xl font-black text-white">{data?.batch_id || "Loading..."}</h2>
            <p className="text-xs text-white/40">Consolidated Production View</p>
          </div>
          <button onClick={onClose} className="p-2 hover:bg-white/10 rounded-full transition text-white/40 hover:text-white">
            <XCircle className="w-6 h-6" />
          </button>
        </div>

        <div className="p-6 max-h-[70vh] overflow-y-auto no-scrollbar">
          {loading ? (
            <div className="space-y-4">
              {[1,2,3].map(i => <div key={i} className="h-20 bg-white/5 rounded-xl animate-pulse" />)}
            </div>
          ) : (
            <div className="space-y-8">
              <section className="grid grid-cols-1 gap-3 md:grid-cols-3">
                <div className="rounded-2xl border border-white/10 bg-white/5 p-4">
                  <p className="text-[10px] font-bold uppercase text-white/35">Customer Revenue</p>
                  <p className="mt-1 text-xl font-black text-yellow-400">{formatAmount(data?.total_revenue)}</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-white/5 p-4">
                  <p className="text-[10px] font-bold uppercase text-white/35">Vendor Cost</p>
                  <p className="mt-1 text-xl font-black text-white">{data?.total_vendor_cost == null ? "Not set" : formatAmount(data.total_vendor_cost)}</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-white/5 p-4">
                  <p className="text-[10px] font-bold uppercase text-white/35">Profit</p>
                  <p className="mt-1 text-xl font-black text-green-300">{data?.total_profit == null ? "Not set" : formatAmount(data.total_profit)}</p>
                </div>
              </section>
              {/* Section 1: Standard Books */}
              <section>
                <div className="flex items-center gap-2 mb-4">
                  <Package className="w-4 h-4 text-yellow-400" />
                  <h3 className="font-bold text-white text-lg">Consolidated Standard Books</h3>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {data?.consolidated?.map((item, i) => (
                    <div key={i} className="p-4 bg-white/5 border border-white/10 rounded-2xl flex justify-between items-center">
                      <div>
                        <p className="font-bold text-white">{item.item_name}</p>
                        <p className="text-[10px] text-white/40">{item.mode} | {item.print_type}</p>
                        <p className="mt-1 text-[10px] text-green-300">
                          Customer {formatAmount(item.customer_revenue)} • Vendor {item.vendor_cost == null ? "Not set" : formatAmount(item.vendor_cost)} • Profit {item.profit == null ? "Not set" : formatAmount(item.profit)}
                        </p>
                      </div>
                      <div className="text-2xl font-black text-yellow-400">x{item.total_quantity}</div>
                    </div>
                  ))}
                </div>
              </section>

              {/* Section 2: Custom Items */}
              <section>
                <div className="flex items-center gap-2 mb-4">
                  <FileText className="w-4 h-4 text-blue-400" />
                  <h3 className="font-bold text-white text-lg">Customized Orders</h3>
                </div>
                <div className="grid gap-3">
                  {data?.custom_items?.map((item, i) => (
                    <div key={i} className="p-4 bg-white/5 border border-white/10 rounded-2xl flex justify-between items-center">
                      <div className="flex items-center gap-4">
                        <div className="w-10 h-10 rounded-xl bg-blue-400/10 flex items-center justify-center text-blue-400">
                          <FileText className="w-5 h-5" />
                        </div>
                        <div>
                          <p className="font-bold text-white">{item.item_name}</p>
                          <p className="text-[10px] text-white/40">{item.user_name} • {item.total_pages} Pages • {item.mode}</p>
                          <p className="mt-1 text-[10px] text-green-300">
                            Customer {formatAmount(item.customer_revenue)} • Vendor {item.vendor_cost == null ? "Not set" : formatAmount(item.vendor_cost)} • Profit {item.profit == null ? "Not set" : formatAmount(item.profit)}
                          </p>
                        </div>
                      </div>
                      <div className="flex items-center gap-4">
                        <span className="px-2 py-1 bg-blue-400 text-black text-[8px] font-bold rounded">CUSTOM</span>
                        <div className="text-xl font-black text-white">x{item.quantity}</div>
                        <a 
                          href={`${API_BASE_URL}/uploads/${item.stored_filename}`}
                          target="_blank" rel="noopener noreferrer"
                          className="p-2 bg-white/10 text-white rounded-lg hover:bg-white/20 transition"
                        >
                          <Download className="w-4 h-4" />
                        </a>
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              {/* Section 3: Delivery Assembly Preview */}
              <section className="bg-white/5 p-6 rounded-3xl border border-white/10">
                <div className="flex items-center gap-2 mb-4">
                  <Truck className="w-4 h-4 text-green-400" />
                  <h3 className="font-bold text-white text-lg">Delivery Assembly Preview</h3>
                </div>
                <div className="space-y-4">
                  {data?.orders?.map(order => (
                    <div key={order.id} className="p-3 border-b border-white/5 last:border-0">
                      <div className="flex justify-between items-start">
                        <p className="font-bold text-white text-sm">{order.user_name}</p>
                        <p className="text-[10px] text-white/40">{order.hostel || order.hostel_name}</p>
                      </div>
                      <p className="text-[10px] text-yellow-400/70 mt-1">
                        {order.items?.map(it => `${it.item_name} x${it.quantity} (${it.item_type || "Book"}, ${it.mode || "-"}, ${it.print_type || "-"})`).join(", ")}
                      </p>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          )}
        </div>
        
        <div className="p-6 bg-white/5 border-t border-white/10 flex justify-end gap-3">
          <button onClick={onClose} className="px-6 py-2.5 bg-white/10 text-white font-bold rounded-xl hover:bg-white/20 transition">
            Close
          </button>
        </div>
      </motion.div>
    </div>
  )
}

export default Admin
