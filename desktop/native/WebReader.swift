// Separate ephemeral browser. No Tauri bridge, filesystem, or app credentials exposed to a page.
import AppKit
import WebKit

let backgroundRead = CommandLine.arguments.dropFirst().first == "--background"
let referenceRead = CommandLine.arguments.dropFirst().first == "--reference"
let extractText = #"""
  (() => {
    const visible = n => n && n.getClientRects().length && getComputedStyle(n).visibility === "visible";
    const headings = [...document.querySelectorAll('h1')].filter(visible).map(x=>x.innerText);
    const heading = (headings[0] || document.title || "").slice(0,1000);
    const access = [...document.querySelectorAll('.paywall,.article-paywall,[data-testid=paywall]')].some(visible);
    if (access || document.querySelector('[itemprop=isAccessibleForFree][content=false i]')) return {error:'limited'};
    for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
      if (/"isAccessibleForFree"\s*:\s*"?false/i.test(script.textContent)) return {error:'limited'};
    }
    const automatic = __BACKGROUND__;
    if (automatic && document.readyState === 'loading') return {error:'loading'};
    if (automatic && (/captcha|access denied|security check|just a moment|sign in to/i.test(heading)
        || [...document.querySelectorAll('input[type=password],iframe[src*=captcha],.g-recaptcha,[aria-modal=true],link[rel=next]')].some(n=>n.tagName==='LINK'||visible(n)))) return {error:'limited'};
    const selected = !automatic && window.getSelection()?.toString().trim();
    if (__REFERENCE__) {
      const root = [...document.querySelectorAll('main,[role=main],article')].find(visible) || document.body;
      const body = selected || root?.innerText.trim();
      if (!body) return {error:'missing'};
      if (body.length > 1000000) return {error:'long'};
      return {heading, body};
    }
    const selectors = ['[itemprop=articleBody]', '[data-testid=article-body]', '[data-module=ArticleBody]',
      '.article-body', '.article__body', '.article-content', '.post-content','.entry-content',
      '.caas-body','.story-body','.release-body','.m-detail--body','article','main'];
    for (const selector of selectors) {
      const candidates = [...document.querySelectorAll(selector)].filter(visible);
      const item = candidates.find(n=>n.querySelector('h1')) ||
          candidates.sort((a,b)=>b.innerText.length-a.innerText.length)[0];
      if (!item) continue;
      let body = selected || item.innerText;
      if (automatic) {
        if (candidates.length > 1 && !item.querySelector('h1')) continue;
        if (selector === 'main' && !item.querySelector('h1')) continue;
        if (/story continues|read (?:the )?full (?:story|article)|subscribers? only|(?:subscribe|register|log in|sign in) (?:now )?to (?:continue|keep|unlock|access|read)/i.test(body)) return {error:'limited'};
        const ignore = 'aside,footer,nav,form,button,figure,[hidden],[aria-hidden=true],.related-stories,.related-posts,.related-articles,.recommendations,.comments,.advertisement,.newsletter-signup,.share-buttons';
        const blocks = [...item.querySelectorAll('p,h2,h3,li,blockquote,tr')].filter(n =>
          visible(n) && !n.closest(ignore) && !n.querySelector('p,li,h2,h3,blockquote,tr') &&
          !/^(?:advertisement|read (?:also|more|next)\s*:|related stories|sponsored links)/i.test(n.innerText.trim()));
        if (blocks.filter(n=>n.tagName==='P' && n.innerText.trim().length>=45).length<2) continue;
        body = blocks.map(n=>n.innerText.trim()).filter(Boolean).join('\n');
      }
      if (body.length > 120000) return {error:'long'};
      if (body.length >= 300) return {heading, body};
    }
    if (selected && selected.length >= 300 && selected.length <= 120000) return {heading,body:selected};
    return {error:'missing'};
  })()
  """#.replacingOccurrences(of: "__BACKGROUND__", with: backgroundRead ? "true" : "false")
  .replacingOccurrences(of: "__REFERENCE__", with: referenceRead ? "true" : "false")

final class Reader: NSObject, WKNavigationDelegate, NSWindowDelegate, WKUIDelegate {
  let web: WKWebView
  let window = NSWindow(
    contentRect: NSRect(x: 0, y: 0, width: 980, height: 760),
    styleMask: [.titled, .closable, .resizable, .miniaturizable],
    backing: .buffered, defer: false)
  let status = NSTextField(labelWithString: "正在打开公开网页…")
  let button = NSButton(title: "导入可见正文", target: nil, action: nil)
  let back = NSButton()
  let next = NSButton()
  let reload = NSButton()
  var timer: Timer?
  var trustedPage = false
  var origin: String?
  var entry: URL?
  var previousBody: String?
  var stable = 0
  var reading = false
  var deadline: Timer?
  var sample: Timer?
  var committedURL: URL?
  var denialTimer: Timer?

  override init() {
    let config = WKWebViewConfiguration()
    if backgroundRead { config.mediaTypesRequiringUserActionForPlayback = .all }
    config.websiteDataStore = .nonPersistent()
    config.preferences.javaScriptCanOpenWindowsAutomatically = false
    web = WKWebView(frame: .zero, configuration: config)
    super.init()
    web.navigationDelegate = self
    web.uiDelegate = self
    web.allowsBackForwardNavigationGestures = !backgroundRead
    window.delegate = self
    window.isReleasedWhenClosed = false
    window.title = "Sell the News · 内置浏览器"
    window.minSize = NSSize(width: 650, height: 460)
    button.target = self
    button.action = #selector(read)
    button.bezelStyle = .rounded
    button.isEnabled = false
    status.lineBreakMode = .byTruncatingTail
    let view = window.contentView!
    let nav = NSStackView()
    nav.orientation = .horizontal
    nav.spacing = 5
    for (control, symbol, label, action) in [
      (back, "chevron.left", "后退", #selector(goBack)),
      (next, "chevron.right", "前进", #selector(goForward)),
      (reload, "arrow.clockwise", "刷新", #selector(refresh)),
    ] {
      control.image = NSImage(systemSymbolName: symbol, accessibilityDescription: label)
      control.imagePosition = .imageOnly
      control.bezelStyle = .rounded
      control.toolTip = label
      control.target = self
      control.action = action
      nav.addArrangedSubview(control)
    }
    updateNavigation()
    status.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    button.setContentCompressionResistancePriority(.required, for: .horizontal)
    for element in [nav, status, button, web] as [NSView] {
      element.translatesAutoresizingMaskIntoConstraints = false
      view.addSubview(element)
    }
    NSLayoutConstraint.activate([
      nav.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 12),
      nav.centerYAnchor.constraint(equalTo: button.centerYAnchor),
      status.leadingAnchor.constraint(equalTo: nav.trailingAnchor, constant: 12),
      status.centerYAnchor.constraint(equalTo: button.centerYAnchor),
      status.trailingAnchor.constraint(lessThanOrEqualTo: button.leadingAnchor, constant: -8),
      button.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -12),
      button.topAnchor.constraint(equalTo: view.topAnchor, constant: 10),
      web.topAnchor.constraint(equalTo: button.bottomAnchor, constant: 10),
      web.bottomAnchor.constraint(equalTo: view.bottomAnchor),
      web.leadingAnchor.constraint(equalTo: view.leadingAnchor),
      web.trailingAnchor.constraint(equalTo: view.trailingAnchor),
    ])
    timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { _ in
      if getppid() == 1 { exit(0) }
    }
  }
  @objc func goBack() { web.goBack() }
  @objc func goForward() { web.goForward() }
  @objc func refresh() { web.reload() }
  func updateNavigation() {
    back.isEnabled = web.canGoBack
    next.isEnabled = web.canGoForward
  }
  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { updateNavigation() }
  // Keep user-activated links targeting a new window inside this isolated viewer.
  func webView(
    _ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
    for action: WKNavigationAction, windowFeatures: WKWindowFeatures
  ) -> WKWebView? {
    if !backgroundRead && action.targetFrame == nil && action.navigationType == .linkActivated
      && action.request.httpMethod == "GET" && action.request.url?.scheme == "https"
    {
      webView.load(action.request)
    }
    return nil
  }
  func show(_ url: URL) {
    if backgroundRead {
      guard CommandLine.arguments.count == 3 else { exit(1) }
      entry = url
      origin = CommandLine.arguments[2]
      window.contentView?.layoutSubtreeIfNeeded()
      deadline = Timer.scheduledTimer(withTimeInterval: 25, repeats: false) { _ in exit(3) }
      sample = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { _ in self.read() }
      web.load(URLRequest(url: url, timeoutInterval: 22))
      return
    }
    window.center()
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
    web.load(URLRequest(url: url, timeoutInterval: 35))
  }
  func windowWillClose(_ notification: Notification) { exit(0) }

  func webView(
    _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    guard action.targetFrame != nil || (!backgroundRead && action.navigationType == .linkActivated),
      let url = action.request.url, url.scheme == "https",
      url.user == nil, url.password == nil, url.port == nil || url.port == 443,
      let host = url.host?.lowercased(),
      host.range(of: #"^(?:[a-z0-9-]+\.)+[a-z]{2,63}$"#, options: .regularExpression) != nil,
      ![".internal", ".localhost", ".local", ".home.arpa"].contains(where: host.hasSuffix),
      !action.shouldPerformDownload, action.navigationType != .formSubmitted,
      action.navigationType != .formResubmitted
    else {
      decisionHandler(.cancel)
      return
    }
    if backgroundRead
      && ((host != origin && url != entry) || action.targetFrame?.isMainFrame != true
        || action.request.httpMethod != "GET" || action.navigationType != .other)
    {
      decisionHandler(.cancel)
      return
    }
    decisionHandler(.allow)
  }
  func webView(
    _ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
    decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
  ) {
    if response.isForMainFrame {
      trustedPage = (response.response as? HTTPURLResponse)?.statusCode == 200
      if backgroundRead {
        guard response.response.url?.host?.lowercased() == origin,
          let http = response.response as? HTTPURLResponse,
          ["text/html", "application/xhtml+xml"].contains(response.response.mimeType ?? ""),
          http.value(forHTTPHeaderField: "Retry-After") == nil,
          http.statusCode == 200 || http.statusCode == 403
        else { exit(4) }
        // A denial itself never yields text. Only accept a normal 200 document
        // if the site subsequently navigates on its own. Never click or submit.
      }
      button.isEnabled = false
    }
    decisionHandler(response.canShowMIMEType ? .allow : .cancel)
  }
  func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
    trustedPage = false
    denialTimer?.invalidate()
    previousBody = nil
    stable = 0
    committedURL = nil
    button.isEnabled = false
    status.stringValue = "正在载入网页…"
  }
  func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
    updateNavigation()
    committedURL = webView.url
    if backgroundRead && !trustedPage {
      denialTimer = Timer.scheduledTimer(withTimeInterval: 6, repeats: false) { _ in exit(4) }
    }
    button.isEnabled = trustedPage
    let host = webView.url?.host ?? ""
    let hint = referenceRead ? "可选中部分文字导入，请勿输入账号密码。" : "请确认全文已展开，可选中正文导入，请勿输入账号密码。"
    status.stringValue = host + "   ·   " + (trustedPage ? hint : "网站未提供可导入的公开正文。")
  }
  func webView(
    _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
    withError error: Error
  ) {
    if backgroundRead { exit(5) }
    status.stringValue = "网页加载失败，可关闭此窗返回阅读器。"
  }
  @objc func read() {
    guard !reading, trustedPage, let url = web.url, let host = url.host,
      !backgroundRead || (url == committedURL && host.lowercased() == origin)
    else { return }
    reading = true
    web.evaluateJavaScript(extractText, in: nil, in: .defaultClient) { result in
      defer { self.reading = false }
      guard self.web.url == url, self.trustedPage,
        case .success(let output) = result, var values = output as? [String: String],
        let body = values["body"]
      else {
        if backgroundRead {
          self.stable = 0
          if case .success(let result) = result, let values = result as? [String: String],
            ["limited", "long"].contains(values["error"] ?? "")
          {
            exit(6)
          }
          return
        }
        self.status.stringValue =
          referenceRead ? "未能提取可见文字或内容过长，请选中需要的文字后重试。" : "未取得可用全文。请检查访问权限，或选中完整正文后再试。"
        return
      }
      if backgroundRead {
        self.stable = self.previousBody == body ? self.stable + 1 : 1
        self.previousBody = body
        guard self.stable >= 3 else { return }
      }
      values["host"] = host
      guard let data = try? JSONSerialization.data(withJSONObject: values) else { return }
      FileHandle.standardOutput.write(data)
      exit(0)
    }
  }
}
let app = NSApplication.shared
app.setActivationPolicy(backgroundRead ? .prohibited : .accessory)
guard let str = readLine(), let url = URL(string: str), url.scheme == "https" else { exit(1) }
let reader = Reader()
reader.show(url)
app.run()
