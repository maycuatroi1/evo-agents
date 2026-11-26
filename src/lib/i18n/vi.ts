// The Vietnamese catalog, the default language of the interface. Campaign content is never translated: only the
// strings of the interface live here. en.ts carries the same keys.

export const vi = {
  "app.name": "Creative Workspace",
  "frame.skip": "Bỏ qua, tới nội dung chính",
  "frame.user": "Đã đăng nhập: {login}",
  "frame.signOut": "Đăng xuất",
  "frame.theme": "Giao diện",
  "frame.theme.dark": "Tối",
  "frame.theme.light": "Sáng",
  "frame.lang": "Ngôn ngữ",
  "lang.vi": "Tiếng Việt",
  "lang.en": "English",

  "nav.label": "Điều hướng chính",
  "nav.home": "Trang chủ",
  "nav.threads": "Thread",
  "nav.crew": "Crew",
  "nav.video": "Video",
  "nav.curator": "Curator",
  "nav.graph": "Graph",
  "nav.library": "Thư viện",
  "nav.soon": "{label}, sắp có",

  "signin.lead": "Không gian sáng tạo của bạn và crew sáu agent.",
  "signin.action": "Đăng nhập bằng tài khoản công ty",

  "home.greeting": "Chào {name}.",
  "home.lead": "Mỗi chiến dịch là một thread. Crew sáu agent làm cùng bạn và chờ bạn ở những chỗ cần người quyết.",
  "home.openThreads": "Mở các thread",
  "home.openLibrary": "Mở thư viện",
  "home.crew": "Crew của bạn",

  "agent.lead.role": "Lập kế hoạch chiến dịch và chia việc cho crew",
  "agent.brand.role": "Giữ giọng nói và quy tắc của brand brain",
  "agent.compliance.role": "Đọc trước mọi thứ, che dữ liệu mật",
  "agent.copy.role": "Viết headline, bài PR và kịch bản",
  "agent.visual.role": "Moodboard, key visual và storyboard",
  "agent.producer.role": "Chạy bảy cổng duyệt và ký duyệt",

  "page.campaigns": "Chiến dịch",
  "page.brandBrain": "Brand brain",
  "page.prompts": "Thư viện P.O.P",
  "page.review": "Phê duyệt",
  "page.curator": "Curator",
  "page.dashboard": "Bảng điều hành",
  "space.none": "Bạn chưa ở brand space nào: nhờ admin thêm bạn vào.",

  "library.lead": "Kiến thức và tài sản dùng chung của các brand space.",
  "library.brandBrain": "Năm tầng kiến thức của thương hiệu, đồng bộ với hub.",
  "library.prompts": "Mẫu prompt P.O.P có phiên bản.",
  "library.dashboard": "Chỉ số chiến dịch cho ban điều hành.",
  "library.review": "Bảy cổng duyệt và ký duyệt ba cấp.",

  "threads.label": "Các thread",
  "threads.new": "Thread mới",
  "threads.needsYou": "Cần bạn, {count}",
  "threads.working": "Crew đang làm, {count}",
  "threads.empty": "Chưa có thread nào.",

  "composer.label": "Nhắn cho crew",
  "composer.placeholder": "Nhắn cho crew. Gõ @ để gọi một agent, / để chạy một thao tác",
  "composer.send": "Gửi",
  "composer.suggestions": "Gợi ý",
  "composer.askFirst": "Hỏi trước khi làm",
  "action.score": "Chấm điểm angle",
  "action.checkDlp": "Kiểm DLP trước khi gửi",
  "action.brief": "Tóm tắt brief",

  "events.switch": "Sự kiện agent",
  "events.by": "bởi {agent}",
  "waiting.title": "Đang chờ bạn",
  "artifact.label": "Artifact",
  "artifact.version": "Phiên bản {n}",
} satisfies Record<string, string>;

export type MessageKey = keyof typeof vi;
