/* Detección de video, audio y galerías, y su cuadro de descarga. */

/* ===== Detección de media + modal de descarga ===== */
const DL_VIDEO_HOSTS = ["youtube.com","youtu.be","youtube-nocookie.com","vimeo.com","dailymotion.com","dai.ly","twitch.tv","tiktok.com","twitter.com","x.com","facebook.com","fb.watch","instagram.com","soundcloud.com","bandcamp.com","streamable.com","rumble.com","odysee.com"];
const DL_GALLERY_HOSTS = ["instagram.com","twitter.com","x.com","nitter.net","reddit.com","redd.it","pinterest.com","pin.it","tumblr.com","flickr.com","deviantart.com","imgur.com","artstation.com","behance.net","weibo.com","vk.com","500px.com"];
const PROVIDER_NAMES = { "youtube.com":"YouTube","youtu.be":"YouTube","youtube-nocookie.com":"YouTube","vimeo.com":"Vimeo","dailymotion.com":"Dailymotion","dai.ly":"Dailymotion","twitch.tv":"Twitch","tiktok.com":"TikTok","twitter.com":"X (Twitter)","x.com":"X (Twitter)","facebook.com":"Facebook","fb.watch":"Facebook","instagram.com":"Instagram","soundcloud.com":"SoundCloud","bandcamp.com":"Bandcamp","streamable.com":"Streamable","rumble.com":"Rumble","odysee.com":"Odysee","reddit.com":"Reddit","redd.it":"Reddit","pinterest.com":"Pinterest","pin.it":"Pinterest","tumblr.com":"Tumblr","flickr.com":"Flickr","deviantart.com":"DeviantArt","imgur.com":"Imgur","artstation.com":"ArtStation","behance.net":"Behance","weibo.com":"Weibo","vk.com":"VK","500px.com":"500px","nitter.net":"Nitter" };
function _hostMatches(host, list) { return list.some(h => host === h || host.endsWith("." + h)); }
function _providerName(host) {
  for (const h in PROVIDER_NAMES) if (host === h || host.endsWith("." + h)) return PROVIDER_NAMES[h];
  return host.replace(/^www\./, "");
}
function _youtubeId(url) {
  const m = url.match(/(?:youtube(?:-nocookie)?\.com\/(?:watch\?v=|embed\/|shorts\/|live\/)|youtu\.be\/)([\w-]{11})/);
  return m ? m[1] : null;
}
const IG_RESERVED = ["p","reel","reels","tv","explore","stories","accounts","direct","about","developer","legal","directory"];
function _igKind(rawUrl, host) {
  if (!(host === "instagram.com" || host.endsWith(".instagram.com"))) return null;
  let segs = []; try { segs = new URL(rawUrl).pathname.split("/").filter(Boolean); } catch (e) { return null; }
  if (!segs.length) return null;
  if (["p","reel","reels","tv"].includes(segs[0])) return "post";
  if (IG_RESERVED.includes(segs[0])) return null;
  return "profile";
}
const CMT_RELIABLE = { "youtube.com":1,"youtu.be":1 };
const CMT_EXPERIMENTAL = { "reddit.com":1,"redd.it":1,"twitter.com":1,"x.com":1,"tiktok.com":1 };
function _commentPlatform(host) {
  for (const h in CMT_RELIABLE) if (host === h || host.endsWith("." + h)) return { plat: h, exp: false };
  for (const h in CMT_EXPERIMENTAL) if (host === h || host.endsWith("." + h)) return { plat: h, exp: true };
  return null;
}
function detectMedia(rawUrl) {
  let host = ""; try { host = new URL(rawUrl).hostname.toLowerCase(); } catch (e) { return null; }
  const isVideo = _hostMatches(host, DL_VIDEO_HOSTS);
  const isGallery = _hostMatches(host, DL_GALLERY_HOSTS);
  if (!isVideo && !isGallery) return null;
  const ytId = _youtubeId(rawUrl);
  const cmt = _commentPlatform(host);
  return { url: rawUrl, name: _providerName(host), isVideo, isGallery, ytId,
           igKind: _igKind(rawUrl, host),
           comments: !!cmt, commentsExp: cmt ? cmt.exp : false,
           thumb: ytId ? `https://i.ytimg.com/vi/${ytId}/hqdefault.jpg` : null };
}

const dlModal = document.getElementById("dlmodal");
function dlHeroFallback(img) { const h = img.parentElement; h.innerHTML = h.dataset.glyph || ""; }
function closeDlModal() { dlModal.classList.add("hidden"); }
function openMediaModal(d) {
  const canVideo = d.isVideo && VIDEO_DL;
  const canGallery = d.isGallery && GALLERY_DL;
  // Hero: thumbnail de YouTube si lo hay, si no un glifo de la plataforma.
  const hero = document.getElementById("dl-hero");
  const glyph = (canGallery && !canVideo)
    ? `<svg class="glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>`
    : `<svg class="glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="m23 7-7 5 7 5zM1 5h15v14H1z"/></svg>`;
  if (d.thumb) hero.innerHTML = `<img src="${escapeHtml(d.thumb)}" alt="" onerror="dlHeroFallback(this)">`;
  else hero.innerHTML = glyph;
  hero.dataset.glyph = glyph;
  const kindTxt = (canVideo && canGallery) ? T("modal.kindMedia", { p: d.name })
    : canVideo ? T("modal.kindVideo", { p: d.name }) : T("modal.kindGallery", { p: d.name });
  document.getElementById("dl-kind").textContent = kindTxt;
  document.getElementById("dl-url").textContent = d.url;

  const u = encodeURIComponent(d.url);
  let opt = "";
  if (canVideo) {
    const hd = FFMPEG_OK ? "" : ` title="${T("modal.qualityHd")}"`;
    const mp3t = FFMPEG_OK ? T("modal.mp3Hd") : T("modal.mp3Native");
    opt += `<div class="dl-opt"><span class="dl-opt-label">${T("modal.lblVideo")}</span><div class="dl-row">
      <select class="dl-qsel qsel"${hd}><option value="best">${T("modal.bestQuality")}</option><option value="1080">1080p</option><option value="720">720p</option><option value="480">480p</option><option value="360">360p</option></select>
      <button class="dl-btn primary" onclick="dlMedia('${u}', this, false)">${DL_ICO}<span>${T("modal.downloadVideo")}</span></button>
      <button class="dl-btn" onclick="dlMedia('${u}', this, true)" title="${mp3t}">${MUSIC_ICO}<span>${T("modal.mp3")}</span></button>
    </div></div>`;
  }
  if (canGallery) {
    opt += `<div class="dl-opt"><span class="dl-opt-label">${T("modal.lblImages")}</span><div class="dl-row">
      <button class="dl-btn primary" onclick="dlGallery('${u}', this)">${GAL_ICO}<span>${T("modal.downloadGallery")}</span></button>
    </div><span class="dl-note">${T("modal.galleryNote")}</span></div>`;
  }
  if (IG_DATA && d.igKind === "post") {
    opt += `<div class="dl-opt"><span class="dl-opt-label">${T("modal.lblPostData")}</span><div class="dl-row">
      <button class="dl-btn" onclick="dlInstagram('${u}', this, 'comments')">${CHAT_ICO}<span>${T("modal.comments")}</span></button>
    </div></div>`;
  }
  if (IG_DATA && d.igKind === "profile") {
    opt += `<div class="dl-opt"><span class="dl-opt-label">${T("modal.lblProfileData")}</span><div class="dl-row">
      <button class="dl-btn" onclick="igFollows('${u}', this, 'followers')">${USERS_ICO}<span>${T("modal.followers")}</span></button>
      <button class="dl-btn" onclick="igFollows('${u}', this, 'followees')">${USERS_ICO}<span>${T("modal.followees")}</span></button>
    </div><span class="dl-note">${T("modal.igFollowNote")}</span></div>`;
  }
  if (COMMENTS_DL && d.comments) {
    opt += `<div class="dl-opt"><span class="dl-opt-label">${T("modal.lblComments")}</span><div class="dl-row">
      <button class="dl-btn" onclick="dlComments('${u}', this, ${d.commentsExp})">${CHAT_ICO}<span>${d.commentsExp ? T("modal.commentsExp") : T("modal.comments")}</span></button>
    </div>${d.commentsExp ? '<span class="dl-note">' + T("modal.commentsExpNote") + '</span>' : ''}</div>`;
  }
  document.getElementById("dl-options").innerHTML = opt;
  dlModal.classList.remove("hidden");
}
dlModal.addEventListener("click", (e) => { if (e.target === dlModal) closeDlModal(); });
document.getElementById("dl-close").addEventListener("click", closeDlModal);
// «o scrapear la página como texto»: desde «Video y audio» eso es ir a «Una página».
document.getElementById("dl-scrape").addEventListener("click", () => {
  closeDlModal();
  if (vistaActual() === "video-y-audio") irA("una-pagina");
  runScrape();
});
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !dlModal.classList.contains("hidden")) closeDlModal(); });
