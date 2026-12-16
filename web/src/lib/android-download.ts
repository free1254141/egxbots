// Served from the Hugging Face CDN so Android's DownloadManager can fetch it
// (egxbots.com is behind Vercel's bot challenge, which returns 429 HTML to the
// DownloadManager user-agent and breaks the phone download).
export const ANDROID_APK_URL =
  "https://huggingface.co/spaces/weeasdwee/AI_BOT/resolve/main/artoro.apk?download=true&v=7768735";
