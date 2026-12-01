const prefersReducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches

export const playCartFlyAnimation = (source) => {
  if (!source || prefersReducedMotion()) return
  const target = document.querySelector('[data-cart-nav-target="true"]')
  if (!target) return

  const from = source.getBoundingClientRect()
  const to = target.getBoundingClientRect()
  if (!from.width || !to.width) return

  const startX = from.left + from.width / 2
  const startY = from.top + from.height / 2
  const endX = to.left + to.width / 2
  const endY = to.top + to.height / 2
  const arcX = (endX - startX) * 0.52
  const arcY = (endY - startY) * 0.4 - 52
  const flyer = document.createElement("div")
  flyer.setAttribute("aria-hidden", "true")
  flyer.style.cssText = `position:fixed;left:${startX}px;top:${startY}px;z-index:9999;width:28px;height:28px;border-radius:999px;pointer-events:none;display:grid;place-items:center;color:#111;background:#facc15;box-shadow:0 0 14px rgba(250,204,21,.95),0 0 30px rgba(250,204,21,.45);transform:translate(-50%,-50%);`
  flyer.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round"><path d="m3 3 2 2 2.4 10.2a2 2 0 0 0 2 1.55h7.8a2 2 0 0 0 1.94-1.5L20 8H6"/><circle cx="10" cy="20" r="1"/><circle cx="18" cy="20" r="1"/></svg>'
  document.body.appendChild(flyer)

  const sparks = [0, 1, 2].map((index) => {
    const spark = document.createElement("i")
    spark.style.cssText = `position:fixed;left:${startX}px;top:${startY}px;z-index:9998;width:${4 - index}px;height:${4 - index}px;border-radius:999px;pointer-events:none;background:#facc15;box-shadow:0 0 8px #facc15;transform:translate(-50%,-50%);`
    document.body.appendChild(spark)
    return spark
  })

  const flight = flyer.animate([
    { transform: "translate(-50%,-50%) scale(.72)", opacity: 0 },
    { transform: "translate(-50%,-50%) scale(1.08)", opacity: 1, offset: 0.16 },
    { transform: `translate(calc(-50% + ${arcX}px),calc(-50% + ${arcY}px)) scale(.9)`, opacity: 1, offset: 0.58 },
    { transform: `translate(calc(-50% + ${endX - startX}px),calc(-50% + ${endY - startY}px)) scale(.32)`, opacity: 0.2 },
  ], { duration: 1100, easing: "ease-in-out", fill: "forwards" })

  sparks.forEach((spark, index) => spark.animate([
    { transform: "translate(-50%,-50%) scale(1)", opacity: 0 },
    { transform: `translate(calc(-50% + ${arcX * (0.4 + index * 0.08)}px),calc(-50% + ${arcY * (0.4 + index * 0.08)}px)) scale(.7)`, opacity: 0.85, offset: 0.4 },
    { transform: `translate(calc(-50% + ${arcX * (0.78 + index * 0.04)}px),calc(-50% + ${arcY * (0.78 + index * 0.04)}px)) scale(.2)`, opacity: 0 },
  ], { duration: 780 + index * 55, delay: index * 55, easing: "ease-in-out", fill: "forwards" }))

  flight.finished.catch(() => {}).finally(() => {
    flyer.remove()
    sparks.forEach((spark) => spark.remove())
    target.animate([
      { transform: "scale(1)" },
      { transform: "scale(1.18)", filter: "drop-shadow(0 0 7px rgba(250,204,21,.95))" },
      { transform: "scale(1)" },
    ], { duration: 260, easing: "cubic-bezier(.2,.9,.3,1)" })
  })
}
