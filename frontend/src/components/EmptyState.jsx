// Illustrated empty screen: mascot image, headline, short copy, a primary action and an optional secondary one.
function EmptyState({ image, imageWidth, imageHeight, imageAlt = "", title, children, primary, secondary }) {
  return (
    <div className="mx-auto flex w-full max-w-[420px] flex-col items-center px-2 py-6 text-center">
      <img
        src={image}
        alt={imageAlt}
        width={imageWidth}
        height={imageHeight}
        className="h-auto w-full max-w-[340px] select-none"
        decoding="async"
        draggable="false"
        onError={(event) => { event.currentTarget.style.display = "none" }}
      />

      <h2 className="mt-2 text-[28px] font-bold leading-tight text-white">{title}</h2>
      <div className="mt-3 space-y-1 text-sm leading-relaxed text-white/60">{children}</div>

      <div className="mt-6 flex w-full max-w-[330px] flex-col items-center gap-3">
        <button
          type="button"
          onClick={primary.onClick}
          className="flex w-full items-center justify-center gap-2 rounded-full bg-yellow-400 px-6 py-3.5 text-[15px] font-semibold text-black transition hover:bg-yellow-300 active:scale-[0.99]"
        >
          {primary.icon}
          {primary.label}
        </button>

        {secondary && (
          <>
            <div className="flex w-full items-center gap-3 text-xs text-white/40" aria-hidden="true">
              <span className="h-px flex-1 bg-white/10" />
              or
              <span className="h-px flex-1 bg-white/10" />
            </div>
            <button
              type="button"
              onClick={secondary.onClick}
              className="flex w-full items-center justify-center gap-2 rounded-full border border-white/15 bg-[#0d0d0d] px-6 py-3.5 text-[15px] font-medium text-white transition hover:border-white/30 active:scale-[0.99]"
            >
              {secondary.icon}
              {secondary.label}
            </button>
          </>
        )}
      </div>
    </div>
  )
}

export default EmptyState
