import { api } from './api'
import { toast } from './components/Toast'

/** 带 X-Account-Id 认证头下载原始协议包（浏览器直接 <a href> 无法注入自定义头）。 */
export async function downloadPackageFile(pid: string): Promise<void> {
  try {
    const blob = await api.downloadPackageBlob(pid)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `contract-package-${pid}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 5000)
  } catch (e: any) {
    toast(e?.message || '下载失败', 'error')
  }
}
