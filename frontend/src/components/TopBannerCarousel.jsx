import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { AnimatePresence, motion } from "framer-motion"
import { Link } from "react-router-dom"
import API, { API_BASE_URL } from "../api/api"
import { optimizeImageUrl, retryImageUrl } from "../utils/imageDelivery"

const AUTO_SLIDE_DELAY = 6500
const IDLE_RESUME_DELAY = 4200
const SWIPE_CONFIDENCE = 9000

const getBannerImage = (banner, mobileView) => {
  if (!banner) return ""
  if (mobileView) return banner.mobile_image_url || banner.mobile_image || banner.image_url || banner.image || ""
  return banner.image_url || banner.image || banner.mobile_image_url || banner.mobile_image || ""
}

const resolveBannerImage = (image) => {
  if (!image) return ""
  if (/^https?:\/\//i.test(image)) {
    return image
  }
  return `${API_BASE_URL}${image.startsWith("/") ? image : `/${image}`}`
}

function TopBannerCarousel() {
  const [banners, setBanners] = useState([])
  const [activeIndex, setActiveIndex] = useState(0)
  const [direction, setDirection] = useState(1)
  const [isPaused, setIsPaused] = useState(false)
  const [isVisible, setIsVisible] = useState(true)
  const [imageRetry, setImageRetry] = useState(0)
  const [imageLoaded, setImageLoaded] = useState(false)
  const [mobileView, setMobileView] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia("(max-width: 767px)").matches : false
  )
  const rootRef = useRef(null)
  const slideTimerRef = useRef(null)
  const resumeTimerRef = useRef(null)
  const dragMovedRef = useRef(false)
  const bannerRetryTimerRef = useRef(null)
  const imageRetryTimerRef = useRef(null)

  const fetchBanners = useCallback(async ({ bypassCache = false } = {}) => {
    let lastError
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        const res = await API.get("/api/banners", { cache: attempt === 0 && !bypassCache })
        setBanners((res.data || []).filter((banner) => banner.active))
        return
      } catch (error) {
        lastError = error
        if (attempt < 2) {
          await new Promise((resolve) => {
            bannerRetryTimerRef.current = window.setTimeout(resolve, 700 * (attempt + 1))
          })
        }
      }
    }
    console.error("Banner loading failed after retries", lastError)
  }, [])

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return undefined
    const query = window.matchMedia("(max-width: 767px)")
    const handleChange = () => setMobileView(query.matches)
    query.addEventListener?.("change", handleChange)
    return () => query.removeEventListener?.("change", handleChange)
  }, [])

  useEffect(() => {
    const initialFetch = window.setTimeout(() => fetchBanners(), 0)
    const handleCacheInvalidated = () => fetchBanners({ bypassCache: true })
    window.addEventListener("api-cache-invalidated", handleCacheInvalidated)
    return () => {
      window.clearTimeout(initialFetch)
      window.clearTimeout(bannerRetryTimerRef.current)
      window.clearTimeout(imageRetryTimerRef.current)
      window.removeEventListener("api-cache-invalidated", handleCacheInvalidated)
    }
  }, [fetchBanners])

  const preparedBanners = useMemo(
    () =>
      banners.map((banner) => {
        const imageToUse = getBannerImage(banner, mobileView)
        return {
          ...banner,
          imageSrc: resolveBannerImage(imageToUse),
        }
      }),
    [banners, mobileView]
  )

  const safeActiveIndex = preparedBanners.length > 0 ? activeIndex % preparedBanners.length : 0

  const pauseAuto = useCallback((resumeDelay = IDLE_RESUME_DELAY) => {
    setIsPaused(true)
    window.clearTimeout(resumeTimerRef.current)
    resumeTimerRef.current = window.setTimeout(() => {
      setIsPaused(false)
    }, resumeDelay)
  }, [])

  const goToIndex = useCallback((index) => {
    setDirection(index > safeActiveIndex ? 1 : -1)
    setImageRetry(0)
    setImageLoaded(false)
    setActiveIndex(index)
    pauseAuto()
  }, [pauseAuto, safeActiveIndex])

  const goBy = useCallback((delta) => {
    if (preparedBanners.length < 2) return
    setDirection(delta > 0 ? 1 : -1)
    setImageRetry(0)
    setImageLoaded(false)
    setActiveIndex((current) => (current + delta + preparedBanners.length) % preparedBanners.length)
  }, [preparedBanners.length])

  useEffect(() => {
    const node = rootRef.current
    if (!node || !("IntersectionObserver" in window)) return undefined

    const observer = new IntersectionObserver(
      ([entry]) => setIsVisible(entry.isIntersecting && entry.intersectionRatio > 0.35),
      { threshold: [0, 0.35, 0.7] }
    )
    observer.observe(node)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const handleVisibility = () => setIsPaused(document.hidden)
    document.addEventListener("visibilitychange", handleVisibility)
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility)
      window.clearTimeout(resumeTimerRef.current)
    }
  }, [])

  useEffect(() => {
    window.clearTimeout(slideTimerRef.current)
    if (preparedBanners.length < 2 || isPaused || !isVisible || document.hidden) return undefined

    slideTimerRef.current = window.setTimeout(() => {
      goBy(1)
    }, AUTO_SLIDE_DELAY)

    return () => window.clearTimeout(slideTimerRef.current)
  }, [goBy, isPaused, isVisible, preparedBanners.length, activeIndex])

  const handleDragEnd = (_, info) => {
    const swipe = Math.abs(info.offset.x) * info.velocity.x
    dragMovedRef.current = Math.abs(info.offset.x) > 10
    if (swipe < -SWIPE_CONFIDENCE || info.offset.x < -80) {
      goBy(1)
    } else if (swipe > SWIPE_CONFIDENCE || info.offset.x > 80) {
      goBy(-1)
    }
    pauseAuto()
    window.setTimeout(() => {
      dragMovedRef.current = false
    }, 120)
  }

  const handleClick = (event) => {
    if (dragMovedRef.current) {
      event.preventDefault()
    }
  }

  const retryBannerImage = () => {
    if (imageRetry >= 2) return
    window.clearTimeout(imageRetryTimerRef.current)
    imageRetryTimerRef.current = window.setTimeout(() => setImageRetry((current) => current + 1), 500 * (imageRetry + 1))
  }

  if (preparedBanners.length === 0) {
    return null
  }

  const banner = preparedBanners[safeActiveIndex] || preparedBanners[0]
  const renderedImageSrc = retryImageUrl(optimizeImageUrl(banner.imageSrc, { width: mobileView ? 900 : 1600 }), imageRetry)
  const bannerSrcSet = /^https:\/\/res\.cloudinary\.com\//i.test(banner.imageSrc)
    ? `${optimizeImageUrl(banner.imageSrc, { width: 640 })} 640w, ${optimizeImageUrl(banner.imageSrc, { width: 960 })} 960w, ${optimizeImageUrl(banner.imageSrc, { width: 1600 })} 1600w`
    : undefined
  const clickable = banner.clickable && banner.link
  const bannerLink = clickable
    ? (/^https?:\/\//i.test(banner.link) ? banner.link : `https://${String(banner.link).replace(/^\/+/, "")}`)
    : ""

  const slide = (
    <div className="premium-card banner-container relative overflow-hidden rounded-2xl border border-white/10 bg-white/5">
      <AnimatePresence mode="wait" custom={direction}>
        <motion.img
          key={renderedImageSrc}
          src={renderedImageSrc}
          srcSet={bannerSrcSet}
          sizes="(max-width: 767px) 100vw, min(980px, 100vw)"
          alt={banner.title || "Banner"}
          className={`banner-img h-full w-full object-cover object-center ${imageLoaded ? "banner-img-loaded" : "banner-img-pending"}`}
          loading={safeActiveIndex === 0 ? "eager" : "lazy"}
          decoding="async"
          fetchPriority={safeActiveIndex === 0 ? "high" : "auto"}
          custom={direction}
          initial={{ opacity: 0, x: direction * 28, scale: 1.012 }}
          animate={{ opacity: 1, x: 0, scale: 1 }}
          exit={{ opacity: 0, x: direction * -18, scale: 0.997 }}
          transition={{ duration: 0.52, ease: [0.22, 1, 0.36, 1] }}
          onLoad={() => setImageLoaded(true)}
          onError={(event) => {
            if (imageRetry < 2) {
              retryBannerImage()
              return
            }
            event.currentTarget.onerror = null
            event.currentTarget.src = "/empty-states/no-books.png"
          }}
        />
      </AnimatePresence>
      <div className="absolute inset-0 bg-gradient-to-r from-black/58 via-black/12 to-transparent" />
      {(banner.title || banner.subtitle) && (
        <div className="absolute inset-x-0 bottom-0 p-4 text-center">
          {banner.title && (
            <p className="text-lg font-semibold text-white">
              {banner.title}
            </p>
          )}
          {banner.subtitle && (
            <p className="mt-1 text-sm text-white/80">
              {banner.subtitle}
            </p>
          )}
        </div>
      )}
    </div>
  )

  return (
    <div ref={rootRef} className="mb-5">
      <motion.div
        className="banner-shell"
        drag="x"
        dragConstraints={{ left: 0, right: 0 }}
        dragElastic={0.16}
        onDragStart={() => pauseAuto(7000)}
        onDragEnd={handleDragEnd}
        onMouseEnter={() => setIsPaused(true)}
        onMouseLeave={() => pauseAuto(1200)}
        style={{ touchAction: "pan-y" }}
      >
        {clickable ? (
          /^\/(?!\/)/.test(String(banner.link)) ? (
            // A path inside the app (for example /refer-and-earn) navigates in place instead of opening a new tab.
            <Link to={banner.link} className="block" onClick={handleClick}>
              {slide}
            </Link>
          ) : (
            <a
              href={bannerLink}
              target="_blank"
              rel="noopener noreferrer"
              className="block"
              onClick={handleClick}
            >
              {slide}
            </a>
          )
        ) : (
          slide
        )}
      </motion.div>

      {preparedBanners.length > 1 && (
        <div className="mt-3 flex items-center justify-center gap-2">
          {preparedBanners.map((item, index) => (
            <button
              key={item.id || index}
              type="button"
              onClick={() => goToIndex(index)}
              aria-label={`Show banner ${index + 1}`}
              className={`banner-dot ${index === safeActiveIndex ? "banner-dot-active" : ""}`}
            />
          ))}
        </div>
      )}

      <style>{`
        .banner-shell {
          width: 100%;
          cursor: grab;
        }

        .banner-shell:active {
          cursor: grabbing;
        }

        .banner-container {
          width: 100%;
          aspect-ratio: 3 / 1;
          overflow: hidden;
          border-radius: 16px;
          contain: paint;
        }

        .banner-img {
          width: 100%;
          height: 100%;
          object-fit: cover;
          object-position: center;
          transition: transform 520ms ease;
          will-change: transform, opacity;
          opacity: 0;
        }

        .banner-img-loaded {
          opacity: 1;
        }

        .banner-img-pending {
          opacity: 0;
        }

        .banner-dot {
          height: 10px;
          width: 10px;
          border-radius: 999px;
          background: rgba(255, 255, 255, 0.26);
          transition: transform 220ms ease, background-color 220ms ease, opacity 220ms ease;
          transform-origin: center;
          will-change: transform;
        }

        .banner-dot-active {
          transform: scaleX(2.8);
          background: #facc15;
          box-shadow: 0 0 18px rgba(250, 204, 21, 0.28);
        }

        @media (hover: hover) and (pointer: fine) {
          .banner-container:hover .banner-img {
            transform: scale(1.022);
          }
        }

        @media (min-width: 768px) {
          .banner-container {
            aspect-ratio: 20 / 7;
          }
        }

        @media (min-width: 1024px) {
          .banner-shell {
            max-width: 980px;
            margin-left: auto;
            margin-right: auto;
          }
        }
      `}</style>
    </div>
  )
}

export default memo(TopBannerCarousel)
