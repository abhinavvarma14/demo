import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { motion, AnimatePresence } from "framer-motion"
import { createPortal } from "react-dom"
import { useNavigate } from "react-router-dom"
import API from "../api/api"
import toast from "react-hot-toast"
import { Eye, X } from "lucide-react"
import { isLoggedIn } from "../utils/auth"
import { getApiErrorMessage } from "../utils/apiError"
import ModeToggle from "./ModeToggle"
import PrintTypeToggle from "./PrintTypeToggle"
import CartButton from "./CartButton"
import QuantityControl from "./QuantityControl"
import { playCartFlyAnimation } from "../utils/cartFlyAnimation"

function BookCard({ book }) {
  const normalizeModeValue = (value) => (typeof value === "string" ? value.trim() : "")
  const navigate = useNavigate()
  const [submitting, setSubmitting] = useState(false)
  const [quantity, setQuantity] = useState(1)
  const [hasAdded, setHasAdded] = useState(false)
  const [pulseKey, setPulseKey] = useState(0)
  const [showDetailsModal, setShowDetailsModal] = useState(false)
  const [showPreviewModal, setShowPreviewModal] = useState(false)
  const [previewInitialLoading, setPreviewInitialLoading] = useState(false)
  const [previewLoadingMore, setPreviewLoadingMore] = useState(false)
  const [previewFailed, setPreviewFailed] = useState(false)
  const [previewPages, setPreviewPages] = useState([])
  const [previewEnded, setPreviewEnded] = useState(false)
  const [previewHasMoreBookPages, setPreviewHasMoreBookPages] = useState(false)
  const previewRequestsRef = useRef(new Map())
  const previewLoadingPagesRef = useRef(new Set())
  const previewScrollRef = useRef(null)
  const previewSentinelRef = useRef(null)
  const [leaveFromDate, setLeaveFromDate] = useState("")
  const [leaveToDate, setLeaveToDate] = useState("")
  const [requestReason, setRequestReason] = useState("")
  const options = useMemo(() => (Array.isArray(book?.options) ? book.options : []), [book?.options])
  const printTypeOptions = useMemo(
    () => [...new Set(options.map((option) => option.print_type || "").filter((value) => value !== undefined))],
    [options]
  )
  const modeOptions = useMemo(
    () => [...new Set(options.map((option) => normalizeModeValue(option.mode)).filter(Boolean))],
    [options]
  )
  const hasModeSelector = modeOptions.length > 0
  const hasSideSelector = printTypeOptions.some(Boolean)
  const isSimpleBook = !hasModeSelector && !hasSideSelector
  const requiresDetails = !!book?.requires_details
  const hasPdfPreview = Boolean(book?.has_pdf_preview)
  const [selectedMode, setSelectedMode] = useState(normalizeModeValue(options[0]?.mode))
  const [selectedPrintType, setSelectedPrintType] = useState(options[0]?.print_type || "")

  const availableOptions = useMemo(() => {
    if (!hasModeSelector) {
      return options
    }

    return options.filter((option) => normalizeModeValue(option.mode) === selectedMode)
  }, [hasModeSelector, options, selectedMode])

  const selectedOption =
    availableOptions.find((option) => (option.print_type || "") === selectedPrintType) ||
    availableOptions[0] ||
    options[0]

  useEffect(() => {
    if (!selectedMode && modeOptions.length > 0) {
      setSelectedMode(modeOptions[0])
    }
  }, [modeOptions, selectedMode])

  useEffect(() => {
    if (availableOptions.length === 0) {
      setSelectedPrintType("")
      return
    }

    const matchingOption = availableOptions.find(
      (option) => (option.print_type || "") === selectedPrintType
    )

    if (!matchingOption) {
      setSelectedPrintType(availableOptions[0].print_type || "")
    }
  }, [availableOptions, selectedPrintType])

  useEffect(() => {
    if (!showDetailsModal && !showPreviewModal) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = "hidden"
    return () => {
      document.body.style.overflow = previousOverflow
    }
  }, [showDetailsModal, showPreviewModal])

  const clearPreviewResources = useCallback(() => {
    for (const controller of previewRequestsRef.current.values()) {
      controller.abort()
    }
    previewRequestsRef.current.clear()
    previewLoadingPagesRef.current.clear()

  }, [])

  useEffect(() => clearPreviewResources, [clearPreviewResources])

  const loadPreviewPage = useCallback(async (pageNumber, isFirstPage = false) => {
    if (!book?.id || previewLoadingPagesRef.current.has(pageNumber)) {
      return
    }

    const controller = new AbortController()
    previewLoadingPagesRef.current.add(pageNumber)
    previewRequestsRef.current.set(pageNumber, controller)
    if (isFirstPage) {
      setPreviewInitialLoading(true)
    } else {
      setPreviewLoadingMore(true)
    }

    try {
      const response = await API.get(`/books/${book.id}/preview-page`, {
        params: { page: pageNumber },
        signal: controller.signal,
      })
      const previewUrl = response.data?.preview_url
      if (typeof previewUrl !== "string" || !previewUrl.startsWith("https://")) {
        throw new Error("Preview response is missing an image URL")
      }
      if (controller.signal.aborted) return

      setPreviewPages((currentPages) =>
        currentPages.some((previewPage) => previewPage.number === pageNumber)
          ? currentPages
          : [...currentPages, { number: pageNumber, url: previewUrl }]
      )
      if (response.data?.is_last_preview_page) {
        setPreviewHasMoreBookPages(Boolean(response.data?.has_more_book_pages))
        setPreviewEnded(true)
      }
    } catch (error) {
      if (controller.signal.aborted || error?.code === "ERR_CANCELED") return
      if (!isFirstPage && error?.response?.status === 404) {
        setPreviewEnded(true)
        return
      }
      console.error("Book preview page failed", error)
      setPreviewFailed(true)
    } finally {
      previewLoadingPagesRef.current.delete(pageNumber)
      previewRequestsRef.current.delete(pageNumber)
      if (!controller.signal.aborted) {
        if (isFirstPage) {
          setPreviewInitialLoading(false)
        } else {
          setPreviewLoadingMore(false)
        }
      }
    }
  }, [book?.id])

  const openPreview = useCallback(() => {
    if (!hasPdfPreview) {
      toast.error("Preview unavailable. Please try again later.")
      return
    }

    clearPreviewResources()
    setPreviewPages([])
    setPreviewEnded(false)
    setPreviewHasMoreBookPages(false)
    setPreviewFailed(false)
    setPreviewLoadingMore(false)
    setShowPreviewModal(true)
    void loadPreviewPage(1, true)
  }, [clearPreviewResources, hasPdfPreview, loadPreviewPage])

  const closePreview = useCallback(() => {
    clearPreviewResources()
    setShowPreviewModal(false)
    setPreviewPages([])
    setPreviewInitialLoading(false)
    setPreviewLoadingMore(false)
    setPreviewFailed(false)
    setPreviewEnded(false)
    setPreviewHasMoreBookPages(false)
  }, [clearPreviewResources])

  useEffect(() => {
    if (
      !showPreviewModal ||
      previewInitialLoading ||
      previewFailed ||
      previewEnded ||
      previewPages.length === 0 ||
      previewPages.length >= 5 ||
      !previewSentinelRef.current
    ) {
      return undefined
    }

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          void loadPreviewPage(previewPages.length + 1)
        }
      },
      { root: previewScrollRef.current, rootMargin: "420px 0px" }
    )
    observer.observe(previewSentinelRef.current)
    return () => observer.disconnect()
  }, [loadPreviewPage, previewEnded, previewFailed, previewInitialLoading, previewPages.length, showPreviewModal])

  useEffect(() => {
    if (
      !showPreviewModal ||
      previewInitialLoading ||
      previewLoadingMore ||
      previewFailed ||
      previewEnded ||
      previewPages.length === 0 ||
      previewPages.length !== 1
    ) {
      return undefined
    }

    // Warm the next small WebP only after the current page has arrived.
    const timer = window.setTimeout(() => {
      void loadPreviewPage(previewPages.length + 1)
    }, 120)
    return () => window.clearTimeout(timer)
  }, [loadPreviewPage, previewEnded, previewFailed, previewInitialLoading, previewLoadingMore, previewPages.length, showPreviewModal])

  const addToCart = async (event) => {
    const sourceButton = event?.currentTarget
    if (!selectedOption) {
      toast.error("Pricing unavailable for this book")
      return
    }

    if (!isLoggedIn()) {
      toast.error("Please login to continue")
      navigate("/login")
      return
    }

    if (requiresDetails && !showDetailsModal) {
      setShowDetailsModal(true)
      return
    }

    if (requiresDetails) {
      if (!leaveFromDate || !leaveToDate) {
        toast.error("Please enter leave dates")
        return
      }
      if (leaveFromDate > leaveToDate) {
        toast.error("From date must be before To date")
        return
      }
      if (!requestReason.trim()) {
        toast.error("Please enter your reason")
        return
      }
    }

    try {
      setSubmitting(true)
      await API.post("/cart/items", {
        item_type: "book",
        book_id: book.id,
        mode: selectedOption.mode || undefined,
        print_type: selectedOption.print_type || undefined,
        quantity,
        leave_date: requiresDetails ? leaveFromDate : undefined,
        leave_to_date: requiresDetails ? leaveToDate : undefined,
        request_reason: requiresDetails ? requestReason.trim() : undefined,
      })
      playCartFlyAnimation(sourceButton)
      setHasAdded(true)
      setPulseKey((current) => current + 1)
      setShowDetailsModal(false)
      toast.success(`${book.name} added to cart`)
    } catch (error) {
      console.log(error)
      toast.error(getApiErrorMessage(error, "Failed to add book"))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <motion.article
      whileHover={{ y: -4 }}
      transition={{ type: "spring", stiffness: 260, damping: 22 }}
      className="premium-card group relative overflow-hidden rounded-2xl bg-[#111111] p-3 shadow-[0_18px_34px_rgba(0,0,0,0.24)]"
    >
      <div className="absolute inset-0 bg-[linear-gradient(180deg,_rgba(255,255,255,0.04),_transparent_24%),radial-gradient(circle_at_bottom_right,_rgba(255,255,255,0.05),_transparent_28%)] opacity-70" />
      {isSimpleBook && (
        <>
          <div className="absolute -right-8 top-14 h-24 w-24 rounded-full bg-yellow-400/8 blur-2xl" />
          <div className="absolute left-4 top-16 h-px w-12 bg-yellow-400/20" />
          <div className="absolute left-4 top-20 h-px w-8 bg-white/10" />
          <div className="absolute left-4 top-24 h-px w-16 bg-white/5" />
        </>
      )}

      <div className="relative">
        <div className="absolute right-0 top-0 flex items-center gap-1 sm:gap-2">
          <div className="rounded-lg border border-yellow-400/35 bg-black px-1.5 py-1 text-[10px] font-semibold text-yellow-400 sm:px-2">
            {book.year || "N/A"}
          </div>
        </div>

        <button
          type="button"
          onClick={openPreview}
          disabled={!hasPdfPreview || previewInitialLoading}
          aria-label={`Preview ${book.name}`}
          title={hasPdfPreview ? "Preview PDF" : "Preview unavailable"}
          className={`absolute right-0 top-9 flex h-8 w-8 items-center justify-center rounded-full border border-yellow-400/50 bg-black text-yellow-400 transition sm:top-10 sm:w-10 ${
            hasPdfPreview
              ? "hover:bg-yellow-400 hover:text-black"
              : "cursor-not-allowed opacity-55"
          }`}
        >
          <Eye className="h-4 w-4" />
        </button>

        <div className="flex items-start justify-between gap-3 pr-20 sm:pr-24">
          <div>
            <h2 className="truncate text-[15px] font-semibold leading-tight text-white sm:text-lg">
              {book.name}
            </h2>
          </div>
        </div>

        <div className="mt-4 flex items-end justify-between gap-3">
          <div>
            <p className="text-xs uppercase tracking-[0.28em] text-white/40">
              Price
            </p>
            <p className="mt-1 text-2xl font-semibold text-yellow-400">
              ₹{selectedOption?.price || 0}
            </p>
            {!isSimpleBook && (
              <p className="mt-1 text-[11px] text-white/45">
                Campus print edition
              </p>
            )}
          </div>

          {!isSimpleBook ? (
            <div className="text-right text-[11px] text-white/50">
              <p>{quantity} copy{quantity > 1 ? "ies" : ""}</p>
              <p className="mt-1 text-white/35">Print ready</p>
            </div>
          ) : (
            <div className="text-right">
              <div className="inline-flex items-center gap-1 rounded-full bg-white/5 px-2 py-1 text-[10px] font-medium text-white/55">
                <span className="h-1.5 w-1.5 rounded-full bg-yellow-400/70" />
                Ready to add
              </div>
            </div>
          )}
        </div>

        <div className={`mt-4 grid ${hasModeSelector && hasSideSelector ? "grid-cols-2" : "grid-cols-1"} gap-2`}>
          {hasSideSelector && (
            <div>
              <p className="mb-2 text-[11px] uppercase tracking-[0.28em] text-white/40">
                Side
              </p>
              <ModeToggle
                value={selectedPrintType}
                onChange={setSelectedPrintType}
                disabled={!selectedOption}
              />
            </div>
          )}

          {hasModeSelector && (
            <div>
              <p className="mb-2 text-[11px] uppercase tracking-[0.28em] text-white/40">
                Mode
              </p>
              <PrintTypeToggle
                value={selectedMode}
                onChange={setSelectedMode}
                options={modeOptions}
                disabled={!selectedOption || modeOptions.length === 0}
              />
            </div>
          )}
        </div>

        {hasAdded && (
          <div className="mt-3">
            <p className="mb-2 text-[11px] uppercase tracking-[0.28em] text-white/40">
              Copies
            </p>
            <QuantityControl
              quantity={quantity}
              visible={hasAdded}
              onDecrease={() => setQuantity((current) => Math.max(1, current - 1))}
              onIncrease={() => setQuantity((current) => current + 1)}
            />
          </div>
        )}

        <div className="mt-3">
          <CartButton
            hasAdded={hasAdded}
            quantity={quantity}
            loading={submitting}
            onClick={addToCart}
            pulseKey={pulseKey}
          />
        </div>
      </div>
      {createPortal(
        <AnimatePresence>
          {showPreviewModal && (
            <motion.div
              className="fixed inset-0 z-[110] flex items-end justify-center bg-black/80 p-0 backdrop-blur-sm sm:items-center sm:p-4"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2 }}
            >
              <motion.div
                className="flex h-[96vh] w-full flex-col overflow-hidden rounded-t-2xl border border-white/10 bg-[#101010] shadow-[0_24px_70px_rgba(0,0,0,0.4)] sm:h-[88vh] sm:max-w-5xl sm:rounded-2xl"
                initial={{ opacity: 0, scale: 0.97, y: 12 }}
                animate={{ opacity: 1, scale: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.97, y: 12 }}
                transition={{ duration: 0.22, ease: "easeOut" }}
              >
                <div className="flex items-center justify-between gap-3 border-b border-white/10 bg-white/[0.03] px-4 py-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-bold text-white">{book.name}</p>
                    <p className="text-xs text-white/40">PDF Preview</p>
                  </div>
                  <button
                    type="button"
                    onClick={closePreview}
                    aria-label="Close preview"
                    className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-white/5 text-white/70 transition hover:bg-white/10 hover:text-white"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>

                <div
                  ref={previewScrollRef}
                  className="relative min-h-0 flex-1 overflow-y-auto bg-black"
                  onContextMenu={(event) => event.preventDefault()}
                >
                  {previewFailed ? (
                    <div className="flex h-full flex-col items-center justify-center px-6 text-center">
                      <p className="text-lg font-bold text-white">Unable to preview this PDF.</p>
                      <p className="mt-2 text-sm text-white/45">Please try again.</p>
                      <button
                        type="button"
                        onClick={openPreview}
                        className="mt-5 rounded-lg bg-yellow-400 px-4 py-2 text-sm font-bold text-black transition hover:bg-yellow-300"
                      >
                        Retry
                      </button>
                    </div>
                  ) : (
                    <div className="mx-auto w-full max-w-4xl p-3 sm:p-5">
                      {previewInitialLoading && previewPages.length === 0 && (
                        <div className="aspect-[0.707/1] w-full animate-pulse rounded-lg bg-white/[0.07]" />
                      )}
                      {previewPages.map((previewPage) => (
                        <figure key={previewPage.number} className="mb-4 overflow-hidden rounded-lg bg-white/[0.03] sm:mb-5">
                          <img
                            src={previewPage.url}
                            alt={`Preview page ${previewPage.number}`}
                            loading={previewPage.number === 1 ? "eager" : "lazy"}
                            draggable={false}
                            className="block h-auto w-full select-none"
                            onDragStart={(event) => event.preventDefault()}
                            onError={() => {
                              console.error("Book preview image could not be decoded", previewPage.number)
                              setPreviewInitialLoading(false)
                              setPreviewLoadingMore(false)
                              setPreviewFailed(true)
                            }}
                          />
                        </figure>
                      ))}
                      {previewLoadingMore && (
                        <div className="aspect-[0.707/1] w-full animate-pulse rounded-lg bg-white/[0.07]" />
                      )}
                      <div ref={previewSentinelRef} className="min-h-px" />
                      {previewEnded && (
                        <div className="border-t border-white/10 py-7 text-center">
                          <p className="text-sm font-semibold text-white/75">Preview ends here</p>
                          {previewHasMoreBookPages ? (
                            <p className="mx-auto mt-2 max-w-sm text-sm leading-6 text-white/45">
                              This is only a preview of the book. The complete book contains all pages. Purchase to get the full printed copy.
                            </p>
                          ) : (
                            <p className="mt-2 text-sm text-white/45">You have reached the end of this book.</p>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body
      )}
      {createPortal(
        <AnimatePresence>
          {showDetailsModal && (
            <motion.div
              className="fixed inset-0 z-[100] flex items-end justify-center bg-black/70 p-3 backdrop-blur-sm sm:items-center"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2 }}
            >
              <motion.div
                className="premium-card w-full max-w-md rounded-2xl bg-[#111111] p-4 shadow-[0_18px_34px_rgba(0,0,0,0.3)]"
                initial={{ opacity: 0, scale: 0.96, y: 8 }}
                animate={{ opacity: 1, scale: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.96, y: 8 }}
                transition={{ duration: 0.2, ease: "easeOut" }}
              >
              <p className="text-sm font-semibold text-white">
                Enter your leave dates and reason
              </p>

              <div className="mt-3 grid grid-cols-2 gap-2">
                <div>
                  <p className="mb-2 text-[11px] uppercase tracking-[0.24em] text-white/45">
                    From
                  </p>
                  <input
                    type="date"
                    value={leaveFromDate}
                    onChange={(event) => setLeaveFromDate(event.target.value)}
                    className="w-full rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-white"
                  />
                </div>
                <div>
                  <p className="mb-2 text-[11px] uppercase tracking-[0.24em] text-white/45">
                    To
                  </p>
                  <input
                    type="date"
                    value={leaveToDate}
                    onChange={(event) => setLeaveToDate(event.target.value)}
                    className="w-full rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-white"
                  />
                </div>
              </div>

              <textarea
                value={requestReason}
                onChange={(event) => setRequestReason(event.target.value)}
                rows={3}
                placeholder="Reason you want this..."
                className="mt-3 w-full rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-white"
              />

              <div className="mt-3 grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setShowDetailsModal(false)}
                  className="rounded-xl border border-white/10 bg-white/5 px-4 py-3 text-sm font-semibold text-white"
                >
                  Cancel
                </button>

                <button
                  type="button"
                  onClick={(event) => addToCart(event)}
                  disabled={submitting}
                  className="rounded-xl bg-yellow-400 px-4 py-3 text-sm font-semibold text-black disabled:opacity-60"
                >
                  {submitting ? "Adding..." : "Add"}
                </button>
              </div>
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body
      )}
    </motion.article>
  )
}

export default memo(BookCard)
