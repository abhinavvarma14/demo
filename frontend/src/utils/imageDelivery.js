const CLOUDINARY_UPLOAD_SEGMENT = "/upload/"

// Cloudinary-only delivery optimisation. Other hosts remain unchanged.
export const optimizeImageUrl = (url, { width, quality = "auto", format = "auto" } = {}) => {
  if (!url || !/^https:\/\/res\.cloudinary\.com\//i.test(url) || url.includes(CLOUDINARY_UPLOAD_SEGMENT + "f_")) return url || ""
  const transforms = [`f_${format}`, `q_${quality}`]
  if (width) transforms.push(`w_${width}`, "c_limit")
  return url.replace(CLOUDINARY_UPLOAD_SEGMENT, `${CLOUDINARY_UPLOAD_SEGMENT}${transforms.join(",")}/`)
}

export const retryImageUrl = (url, attempt) => {
  if (!url || !attempt) return url
  return `${url}${url.includes("?") ? "&" : "?"}batprint_image_retry=${attempt}`
}
