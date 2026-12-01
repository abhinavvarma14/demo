import { useCallback, useEffect, useState } from "react"
import { ClipboardList, Search, Truck } from "lucide-react"
import API from "../api/api"
import toast from "react-hot-toast"
import { getApiErrorMessage } from "../utils/apiError"

const STATUS_OPTIONS = [
  { value: "", label: "All active orders" },
  { value: "approved", label: "Order confirmed" },
  { value: "printing", label: "Printing started" },
  { value: "printing_completed", label: "Printing completed" },
  { value: "binding_packaging", label: "Binding & packaging" },
  { value: "ready_for_delivery", label: "Ready for delivery" },
  { value: "out_for_delivery", label: "Out for delivery" },
  { value: "delivered", label: "Delivered" },
]

const NEXT_STATUS_OPTIONS = STATUS_OPTIONS.slice(1)

function displayStatus(status) {
  return STATUS_OPTIONS.find((option) => option.value === status)?.label || status?.replaceAll("_", " ") || "Order confirmed"
}

function OperationsWorkspace() {
  const [orders, setOrders] = useState([])
  const [loading, setLoading] = useState(true)
  const [actionLoading, setActionLoading] = useState("")
  const [statusFilter, setStatusFilter] = useState("")
  const [search, setSearch] = useState("")

  const refreshOrders = useCallback(async () => {
    try {
      setLoading(true)
      const params = {}
      if (statusFilter) params.status = statusFilter
      if (search.trim()) params.query = search.trim()
      const response = await API.get("/manager/orders", { params, cache: false })
      setOrders(Array.isArray(response.data) ? response.data : [])
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to load orders"))
    } finally {
      setLoading(false)
    }
  }, [search, statusFilter])

  useEffect(() => {
    const timer = window.setTimeout(refreshOrders, search ? 250 : 0)
    return () => window.clearTimeout(timer)
  }, [refreshOrders, search])

  const updateStatus = async (order, status) => {
    if (status === order.status) return
    setActionLoading(`${order.id}:${status}`)
    try {
      const response = await API.put(`/manager/orders/${order.id}/status`, { status })
      setOrders((current) => current.map((item) => item.id === order.id ? { ...item, status: response.data.status } : item))
      toast.success("Order status updated")
    } catch (error) {
      toast.error(getApiErrorMessage(error, "Unable to update order status"))
    } finally {
      setActionLoading("")
    }
  }

  return (
    <div className="min-h-screen bg-[#050505] px-4 pb-28 pt-24">
      <div className="mx-auto max-w-7xl space-y-6">
        <header>
          <div className="flex items-center gap-2 text-yellow-400"><ClipboardList className="h-5 w-5" /><span className="text-sm font-black uppercase tracking-[0.24em]">BatPrint</span></div>
          <h1 className="mt-2 text-3xl font-black text-white md:text-5xl">Order workflow</h1>
          <p className="mt-2 text-sm text-white/50">Track paid orders from confirmation through delivery.</p>
        </header>

        <section className="premium-card rounded-2xl border border-white/10 bg-white/[0.03] p-4">
          <div className="grid gap-3 md:grid-cols-[1fr_240px]">
            <label className="flex items-center gap-3 rounded-xl border border-white/10 bg-black/20 px-3 text-white/50">
              <Search className="h-4 w-4" />
              <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search order, customer, or phone" className="w-full bg-transparent py-3 text-sm text-white outline-none placeholder:text-white/30" />
            </label>
            <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)} className="rounded-xl border border-white/10 bg-black/20 px-3 py-3 text-sm text-white outline-none">
              {STATUS_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </div>
        </section>

        {loading ? <div className="h-56 animate-pulse rounded-2xl border border-white/10 bg-white/5" /> : orders.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-white/10 p-14 text-center text-sm text-white/40">No paid orders match these filters.</div>
        ) : (
          <div className="grid gap-4">
            {orders.map((order) => (
              <article key={order.id} className="premium-card rounded-2xl border border-white/10 bg-white/[0.04] p-5">
                <div className="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded bg-yellow-400/10 px-2 py-1 text-xs font-bold text-yellow-300">ORDER BP{order.id}</span>
                      <span className="rounded bg-white/5 px-2 py-1 text-xs font-semibold capitalize text-white/60">{displayStatus(order.status)}</span>
                    </div>
                    <div className="mt-4 grid gap-4 sm:grid-cols-3">
                      <div><p className="text-[10px] font-bold uppercase tracking-wider text-white/35">Customer</p><p className="mt-1 font-semibold text-white">{order.user_name || "-"}</p></div>
                      <div><p className="text-[10px] font-bold uppercase tracking-wider text-white/35">Contact</p><p className="mt-1 text-sm text-white/70">{order.contact_number || order.phone_number || "-"}</p></div>
                      <div><p className="text-[10px] font-bold uppercase tracking-wider text-white/35">Delivery</p><p className="mt-1 text-sm text-white/70">{order.hostel || order.hostel_name || "-"} · {order.block || "-"} · Room {order.room_number || "-"}</p></div>
                    </div>
                    <div className="mt-4 space-y-1 border-t border-white/10 pt-4 text-sm text-white/60">
                      {(order.items || []).map((item) => <p key={item.id}>{item.item_name || "Unnamed item"} ×{item.quantity || 1} · {item.mode || "-"} / {item.print_type || "-"}{item.delivery_speed && item.delivery_speed !== "standard" ? ` · ${item.delivery_speed}` : ""}</p>)}
                    </div>
                  </div>
                  <label className="block w-full lg:w-56">
                    <span className="mb-2 flex items-center gap-2 text-xs font-semibold text-white/55"><Truck className="h-4 w-4 text-yellow-300" />Update progress</span>
                    <select value={order.status} disabled={Boolean(actionLoading)} onChange={(event) => updateStatus(order, event.target.value)} className="w-full rounded-xl border border-white/10 bg-black/30 p-3 text-sm text-white outline-none disabled:opacity-60">
                      {NEXT_STATUS_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                    </select>
                  </label>
                </div>
              </article>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export default OperationsWorkspace
