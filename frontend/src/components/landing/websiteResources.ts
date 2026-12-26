export type SiteText = readonly [zh: string, en: string];

type BlogPost = {
  category: SiteText;
  date: string;
  title: SiteText;
  summary: SiteText;
  href: string;
  englishHref?: string;
  featured?: boolean;
  metrics?: readonly { value: string; label: SiteText }[];
};

export const blogPosts: readonly BlogPost[] = [
  {
    featured: true,
    category: ['技术报告', 'Technical Report'],
    date: '2026-12',
    title: ['从一次答疑到持续学习', 'From a Single Answer to Continuous Learning'],
    summary: [
      '四层投影架构与 ULE 运行时如何把答疑、练习和复习连在一起。报告呈现 TutorBench、MRBench V2、XES3G5M 与 Eedi 的离线配对评测。',
      'How UniMind.ai’s four-layer projection architecture and ULE runtime connect answers, practice, and review, with paired offline evaluations on TutorBench, MRBench V2, XES3G5M, and Eedi.',
    ],
    metrics: [
      { value: '72.75%', label: ['TutorBench 关键评分项 +8.28 pp', 'TutorBench key rubrics +8.28 pp'] },
      { value: '95.00%', label: ['MRBench V2 不提前给答案', 'MRBench V2 answer withheld'] },
      { value: '+11.21 pp', label: ['Eedi 误解诊断 MAP@25', 'Eedi misconception MAP@25'] },
    ],
    href: '/technical-report/',
    englishHref: '/technical-report/?lang=en',
  },
  {
    category: ['架构', 'Architecture'],
    date: '2026-12',
    title: ['分层投影架构与 ULE 运行时', 'Layered Projection Architecture & ULE Runtime'],
    summary: [
      '了解学习事实如何经过四层投影形成小宇的学习视图，以及 ULE 如何复核权限、执行操作和追踪写回。',
      'Follow learning records through the four projection layers and see how ULE checks permissions, runs actions, and traces writebacks.',
    ],
    href: '/resources/docs#architecture',
  },
  {
    category: ['指南', 'Guide'],
    date: '2026-12',
    title: ['从一道卡住的题开始：小宇学习项目入门', 'Start with One Stuck Problem: Xiaoyu Guide'],
    summary: [
      '从眼下的问题出发，跟着四步建立第一个学习项目，再用一道新题检查自己是否学会。',
      'Start with the problem in front of you, build your first Xiaoyu project in four steps, then try a new problem to check your understanding.',
    ],
    href: '/resources/getting-started',
  },
  {
    category: ['实践', 'Solutions'],
    date: '2026-12',
    title: ['把随课伴学带进已有课程：机构接入实践', 'Bringing Lesson Support into Your Courses'],
    summary: [
      '从上传视频、检查讲稿到发布课程和发放邀请码，看看学员如何在视频旁直接向小宇提问。',
      'Upload videos, review transcripts, publish lessons, and invite learners to ask Xiaoyu questions as they watch.',
    ],
    href: '/enterprise',
  },
];

type Entry = {
  id: string;
  title: SiteText;
  body: SiteText;
  steps?: SiteText[];
  prompt?: SiteText;
  link?: readonly [href: string, label: SiteText];
};

type Resource = {
  path: string;
  title: SiteText;
  intro: SiteText;
  entries: Entry[];
};

export const institutionSettings = '/settings?section=institution';
const downloads = '/product#download';

export const resources: Resource[] = [
  {
    path: '/resources/getting-started',
    title: ['入门指南', 'Getting started'],
    intro: ['从一个想弄懂的问题出发。跟着四步，在小宇里建好第一个学习项目，并用一道新题检验理解。', 'Start with a question you want to understand. In four steps, set up a project in Xiaoyu and check your understanding with a new problem.'],
    entries: [
      {
        id: 'sign-in', title: ['打开小宇，先问一个问题', 'Open Xiaoyu and ask a question'],
        body: ['先问一件你卡住的事。比如你知道债券会付利息，却不明白为什么市场利率上升时，债券价格会下跌。', 'Start with something you are stuck on. You may know that bonds pay interest and still wonder why prices fall when market rates rise.'],
        steps: [
          ['打开 UniMind.ai，选择「验证码登录 / 注册」，输入邮箱并发送验证码。已有密码的账号也可以切到「密码登录」。', 'Open UniMind.ai, choose the email-code tab, enter your email, and request a code. If you already have a password, you can use the password tab.'],
          ['打开「小宇」，在自由对话里发送下方示例，或换成你手头的问题。可以先追问一个具体步骤，再决定是否需要建项目。', 'Open Xiaoyu and use the prompt below in a free conversation, or replace it with your own question. Ask about a specific step before deciding whether to create a project.'],
        ],
        prompt: ['我知道债券会付利息。用一个只有两期现金流的例子，解释为什么市场利率上升时，债券价格会下跌。', 'I know bonds pay interest. Use an example with just two cash flows to explain why bond prices fall when market rates rise.'],
        link: ['/xiaoyu', ['打开小宇', 'Open Xiaoyu']],
      },
      {
        id: 'project', title: ['为这个目标建一个项目', 'Create a project for your goal'],
        body: ['如果你想继续学债券定价，就把目标和后续对话放进同一个项目。', 'If you want to keep studying bond pricing, use a project to keep your goal and follow-up conversations together.'],
        steps: [
          ['在小宇侧栏的「项目」旁点加号。把项目命名为「债券定价」，在「项目背景与要求」里写下一个能检验的学习目标。', 'Select the plus next to Projects in Xiaoyu’s sidebar. Name it “Bond pricing” and write a goal you can check in the project instructions.'],
          ['有讲义的话，可以先上传，再点「创建项目」。再次学习时，从侧栏展开这个项目，回到原来的学习进度与会话。', 'Upload your handouts if you have any, then choose Create project. When you return, expand it in the sidebar to pick up with the same study progress and conversations.'],
        ],
        prompt: ['项目名称：债券定价。学习目标：能用现值计算一只债券的价格，并解释利率变化的影响。', 'Project name: Bond pricing. Goal: Calculate a bond’s price using present value and explain the effect of a rate change.'],
      },
      {
        id: 'materials', title: ['用资料确定学习范围', 'Use material to define your scope'],
        body: ['拿正在用的讲义或课程来定范围，再用知识图谱找一个可着手的起点。', 'Use a handout or course you are already studying to define the scope, then use a knowledge map to find a starting point.'],
        steps: [
          ['点击「添加资料」，上传一份相关的讲义 PDF，或加入你有权限的站内课程。等资料处理完成后，在列表中勾选它。', 'Choose Add materials, then upload a relevant PDF handout or add a course you have access to. Wait for it to finish processing, then select it in the list.'],
          ['在「学习主题」填写「债券定价」，点「构建知识图谱」。打开图谱后，从你尚未掌握的知识块开始，例如现值与折现率。', 'Enter “Bond pricing” as the learning topic and choose Build knowledge map. Once the map opens, pick an unfamiliar topic, such as present value or discount rates.'],
        ],
        link: ['/resources/manual#notes', ['查看资料与笔记的用法', 'Read about materials and notes']],
      },
      {
        id: 'practice', title: ['独立做一题，再看反馈', 'Try a problem before reading the feedback'],
        body: ['让小宇换一组数字出题，看看你能不能自己算出价格，并说清利率变化的影响。', 'Ask Xiaoyu for a problem with different numbers. See whether you can calculate the price and explain the effect of a rate change by yourself.'],
        steps: [
          ['作答时写出每期票息、到期本金和折现率，再算出它们的现值。把中间步骤和答案一起发给小宇。', 'List the coupon payments, principal repayment, and discount rate, then calculate their present values. Share the intermediate steps as well as the answer.'],
          ['看完反馈后，换一个市场利率重新做一遍，试着在计算前说清价格变化方向。把仍然不确定的步骤留在项目对话里。', 'After reading the feedback, try again with a different market rate. Predict the direction of the price change before calculating, and keep any unresolved steps in the project conversation.'],
        ],
        prompt: ['给我一道两年期债券定价题，先只给题目。我交答案后，再帮我检查是哪一步算错了。', 'Give me a two-year bond pricing problem and show only the question. After I submit my answer, help me find where I went wrong.'],
      },
    ],
  },
  {
    path: '/resources/manual',
    title: ['用户手册', 'User manual'],
    intro: ['按功能查操作。你可以从这里找到项目、资料、课程、练习和账号服务的入口。', 'Find the steps for using projects, materials, courses, practice, and account services.'],
    entries: [
      {
        id: 'xiaoyu', title: ['小宇与学习项目', 'Xiaoyu and projects'],
        body: ['一个具体问题可以在「自由对话」里直接问。要连续学习同一个主题，可以用项目整理对话和学习资料。', 'Use a free conversation for a specific question. Create a project to keep conversations and materials together as you study a topic over time.'],
        steps: [
          ['在小宇侧栏「项目」旁点加号，填写名称。在个人空间还可以上传附件和资料，按需填写项目背景与要求。', 'Select the plus next to Projects and enter a name. In your personal space, you can also upload files and add optional instructions.'],
          ['打开已有项目，在侧栏找回对应会话。使用知识图谱时，可以从一个知识块进入相关对话。', 'Open an existing project to find its conversations in the sidebar. In a knowledge map, open a topic to find its related conversations.'],
          ['同一主题需要换个角度时，在项目内开始一段新对话。要调整目标或背景，在项目菜单打开「项目设置」。', 'Start a new conversation inside the same project when you want to approach the topic from a different angle. To update the goal or background, open Project settings from the project menu.'],
        ],
        link: ['/xiaoyu', ['打开小宇', 'Open Xiaoyu']],
      },
      {
        id: 'notes', title: ['资料与笔记', 'Materials and notes'],
        body: ['项目资料用来限定学习范围。笔记可以用来保留你自己的解释、例题和待解决的问题。', 'Project sources define what you are studying. Use notes to keep your own explanations, worked examples, and open questions.'],
        steps: [
          ['在个人空间的项目里打开「添加资料」。可以上传文档、图片或音视频，导入公开 HTTPS 网页，也可添加有权限的站内课程。', 'In a personal project, choose Add materials to upload documents, images, audio, or video, import a public HTTPS page, or add a course you have access to.'],
          ['本地课件可从 PDF、DOCX、PPTX、MD 或 TXT 开始。导入网页时，使用无需登录即可打开的公开 HTTPS 链接。', 'For local course materials, start with PDF, DOCX, PPTX, MD, or TXT. For web imports, use a public HTTPS link that opens without signing in.'],
          ['资料处理完成后，选中要用于构建的资料，核对主题和已选份数，再点击「构建知识图谱」。若失败后出现「断点续建」，可以从保存的进度继续。', 'Once the sources are processed, select them, check the topic and source count, then choose Build knowledge map. If a failed build offers Resume, continue from its saved progress.'],
          ['到「笔记」新建笔记本或笔记，用标签整理。向小宇提问时，可以选入相关笔记作为本次参考。', 'In Notes, create a notebook or a note, and organize it with tags. When asking Xiaoyu a question, select a relevant note as a reference.'],
        ],
        link: ['/notes', ['打开笔记', 'Open Notes']],
      },
      {
        id: 'courses', title: ['机构课程和随课伴学', 'Institution courses and lesson support'],
        body: ['用你已有的 UniMind.ai 账号加入机构。机构开通的课程会出现在相应学习空间。', 'Join an institution with your existing UniMind.ai account. Courses the institution grants you will appear in its workspace.'],
        steps: [
          ['打开「设置 → 机构与学习服务」，验证邀请码，核对机构、课程和服务期限后确认加入。', 'Go to Settings → Institutions and learning services. Verify the invitation code, check the institution, courses, and service dates, then confirm.'],
          ['切换到该机构空间，从课程列表打开课程，选择要看的课节。', 'Switch to the institution workspace, open a course from the course list, and select a lesson.'],
          ['在已开通伴学的课节里，把视频停在没跟上的位置，在播放器旁选择「问小宇」。例如问「刚才把哪笔现金流折现了？」有时间点引用时，点它回看对应片段。', 'In a lesson with Xiaoyu enabled, pause where you got stuck and choose Ask Xiaoyu. Try “Which cash flow was discounted just now?” If the answer has a timestamp citation, open it to revisit that segment.'],
          ['想留着课后看，可以在小宇回答下方点「存为笔记」。之后在同一个学习空间的「笔记」里打开。', 'To revisit an answer after class, choose Save as note below Xiaoyu’s response. Find it later in Notes in the same workspace.'],
        ],
        link: [institutionSettings, ['打开机构与学习服务', 'Open institution settings']],
      },
      {
        id: 'practice', title: ['练习、反馈与复习', 'Practice, feedback, and review'],
        body: ['先作答，再对照反馈。把要复习的内容具体到一个知识点或一道错题。', 'Answer first, then read the feedback. Pick a specific topic or missed question to review.'],
        steps: [
          ['在小宇对话中说明刚学的主题，请它提供例题或新题。提交你的作答和推理过程，请它指出具体错误。', 'Tell Xiaoyu what you just studied and ask for an example or a new question. Share your answer and reasoning, and ask where you went wrong.'],
          ['在开通练习的课程空间，可以从课程练习入口提交作答，并查看解析、作答记录及错题。', 'In a course workspace with practice enabled, submit from the practice area to see explanations, answer history, and missed questions.'],
          ['复习时先盖住解析，写出关键条件和解题步骤。再对照原题，把错误归到一个需要重学的知识点，或请小宇换一个条件再出题。', 'When reviewing, cover the explanation and reconstruct the conditions and solution steps. Then compare with the original problem and identify a topic to revisit, or ask Xiaoyu for a variation.'],
        ],
      },
      {
        id: 'account', title: ['账号、额度与客户端', 'Account, usage, and apps'],
        body: ['网页与客户端使用同一个 UniMind.ai 账号。登录后，可在「我的服务」查当前学习服务、AI 问答额度和订单。', 'Use the same UniMind.ai account on the web and in the app. Open My services for your current learning services, AI usage, and orders.'],
        steps: [
          ['额度快用完时，先在「我的服务」核对剩余量及恢复时间。机构课和课程权限则在「设置 → 机构与学习服务」核对。', 'Check your remaining usage and reset time in My services. For institution courses and access, go to Settings → Institutions and learning services.'],
          ['更换设备后，用原来的邮箱登录，核对空间名称，再找原来的项目、笔记或课程。', 'On a new device, sign in with your original email and check the workspace name before looking for existing projects, notes, or courses.'],
        ],
        link: ['/billing', ['查看我的服务', 'Open My services']],
      },
    ],
  },
  {
    path: '/resources/help',
    title: ['帮助中心', 'Help center'],
    intro: ['登录、课程或客户端遇到问题时，先按下面的步骤检查。', 'Try these steps if you run into sign-in, course, or app issues.'],
    entries: [
      {
        id: 'password', title: ['忘记密码怎么办？', 'What if I forgot my password?'],
        body: ['可用同一邮箱的验证码登录。首次设置密码可在「设置 → 账户 → 设置密码」验证邮箱后完成。已有密码可在支持「忘记密码」的登录页重置。', 'Sign in with an email code. To set your first password, verify your email under Settings → Account → Set password. To reset an existing password, use Forgot password where available.'],
        link: ['/login', ['打开登录页', 'Open sign-in']],
      },
      {
        id: 'verification', title: ['为什么没收到邮箱验证码？', 'Why didn’t I get an email code?'],
        body: ['核对邮箱拼写，检查垃圾邮件和邮箱拦截规则。在发送按钮的倒计时结束后，可以再申请一次，输入最后收到的验证码。', 'Check the email address, spam folder, and mail filters. After the resend countdown ends, request a new code and use the most recent one you received.'],
      },
      {
        id: 'missing-course', title: ['为什么找不到机构开通的课程？', 'Why can’t I find my institution’s course?'],
        body: ['在「机构与学习服务」中核对机构和服务期限，再切到相应机构空间。仍找不到时，请让机构管理员核对本账号的课程授权。', 'Check the institution and service dates in Settings, then switch to its workspace. If the course is still missing, ask the institution administrator to check your account’s course access.'],
        link: [institutionSettings, ['核对机构与学习服务', 'Check institution access']],
      },
      {
        id: 'invite', title: ['机构邀请码无法使用怎么办？', 'What if my institution invitation code does not work?'],
        body: ['先确认邀请码复制完整。若验证仍不通过，请机构管理员检查邀请码是否已过领取截止日、用完名额或被停用。', 'Make sure you copied the whole code. If it still fails, ask the institution administrator if the claim deadline passed, the limit was reached, or the code was disabled.'],
      },
      {
        id: 'source-import', title: ['资料导入后一直在处理怎么办？', 'What if an imported source is still processing?'],
        body: ['先在原项目的资料列表查看状态。网页导入时，确认链接可以在未登录的浏览器里直接打开。文件导入时，先确认文件能正常打开。看到失败提示后，按提示更换或重新添加资料，再勾选已经就绪的来源构建图谱。', 'Check the source status in the original project. For a web import, confirm the link opens in a browser where you are signed out. For a file import, check that the file itself opens. If processing fails, follow the message and replace or add the source again, then select sources that are ready before building a map.'],
        link: ['/resources/manual#notes', ['查看资料导入步骤', 'See the import steps']],
      },
      {
        id: 'missing-notes', title: ['切换空间后找不到笔记或对话怎么办？', 'What if notes or chats are missing after a workspace switch?'],
        body: ['先核对登录邮箱和页面左上方的空间。笔记、项目和对话留在创建它们的空间。切回原来的个人空间或机构空间，再从笔记目录或小宇会话列表查找。', 'Check your sign-in email and the workspace name in the upper left. Notes, projects, and conversations stay in the workspace where you created them. Return to the original personal or institution workspace, then check Notes or Xiaoyu’s conversation list.'],
        link: ['/resources/docs#workspaces', ['查看空间与权限说明', 'Read about workspace access']],
      },
      {
        id: 'usage', title: ['去哪里看剩余 AI 问答额度？', 'Where can I see my remaining AI usage?'],
        body: ['登录后打开「我的服务」，查看当前配额、剩余用量和恢复时间。若你正在使用机构提供的服务，也请核对当前所在的学习空间。', 'Sign in and open My services for your allowance, remaining usage, and reset time. If you use an institution’s service, also check which workspace you are in.'],
        link: ['/billing', ['查看我的服务', 'Open My services']],
      },
      {
        id: 'download', title: ['在哪里下载或更新客户端？', 'Where can I download or update the app?'],
        body: ['在官网下载区选择与你的系统和处理器匹配的安装包。若该选项暂未提供版本，可以先使用网页版。安装后用同一个邮箱登录，并切回原先的学习空间。', 'Choose an installer that matches your operating system and processor. If there is currently no build for your option, use the web app. After installation, sign in with the same email and return to your original workspace.'],
        link: [downloads, ['前往下载区', 'Go to downloads']],
      },
    ],
  },
  {
    path: '/resources/docs',
    title: ['文档', 'Documentation'],
    intro: ['查阅学习空间与权限、机构接入流程、UniMind.ai 的分层投影架构，以及客户端入口。', 'Reference material for workspace access, institution onboarding, the layered projection architecture, and app availability.'],
    entries: [
      {
        id: 'workspaces', title: ['学习空间与权限', 'Workspaces and access'],
        body: ['同一个账号可以切换个人与机构空间。课程与服务的可用范围由所在空间和当前授权决定。', 'The same account can switch between personal and institution workspaces. Available courses and services depend on the workspace and your current access.'],
        steps: [
          ['账号层共用邮箱、密码与订单。项目、会话、笔记和学习记录跟着创建它们的空间保存。', 'Your email, password, and orders belong to your account. Projects, conversations, notes, and learning records remain in the workspace where you created them.'],
          ['机构学员能看到已授权且已发布的课程。课程列表、播放器、讲稿和随课伴学沿用同一课程授权。', 'Institution learners see the published courses they have been granted. The course list, player, transcript, and in-lesson support all use that same grant.'],
          ['管理员管理本机构的课程、学员和邀请码。退出机构后会失去该机构的课程授权，个人空间仍可继续使用。重新加入需要有效邀请码。', 'Administrators manage courses, learners, and invitations for their institution. Leaving removes access to its courses. Your personal workspace stays available. Rejoining requires a valid invitation.'],
        ],
        link: ['/resources/manual#courses', ['查看加入机构的操作', 'See how to join an institution']],
      },
      {
        id: 'institution', title: ['机构接入', 'Institution onboarding'],
        body: ['合作开通后，具备权限的管理员可以在「设置 → 机构与学习服务」创建机构空间。用下面的顺序完成首批课程发布和学员接入。', 'Once enterprise service is enabled, an authorized administrator can create an institution workspace in Settings → Institutions and learning services. Follow this sequence to publish the first courses and enroll learners.'],
        link: [institutionSettings, ['打开机构与学习服务', 'Open institution settings']],
      },
      {
        id: 'architecture', title: ['分层投影架构', 'Layered projection architecture'],
        body: ['系统以版本化事实为权威来源。状态从事实派生，决策依状态编排，视图从下层投影。层间依赖只指向下层，派生结果可沿来源引用追溯到原始事实。', 'Versioned facts are the source of truth. State is derived from facts, decisions use that state, and views project lower layers. Dependencies point down the stack, and derived results retain references to their source facts.'],
        steps: [
          ['以随课提问为例。原始讲稿及其时间段属于 L1，关联课程内容的知识结构由 L2 派生。', 'Consider a question asked during a lesson. The original transcript and its timestamps belong to L1. The associated knowledge structure is derived in L2.'],
          ['L3 根据当前问题和学习场景组织教学动作。L4 在播放器旁呈现讲解，并把讲稿来源呈现为可跳转的引用。', 'L3 organizes teaching actions around the current question and context. L4 shows the explanation beside the player and renders transcript sources as citations learners can follow.'],
          ['结果携带来源标识与版本。更换讲稿版本或撤销课程授权后，系统依据事实层更新依赖它的状态与视图。', 'Results carry source identifiers and versions. When a transcript revision changes or course access is revoked, the system updates dependent state and views against the facts layer.'],
        ],
        link: ['/product#architecture', ['查看架构图', 'View the architecture diagram']],
      },
      {
        id: 'clients', title: ['网页与客户端', 'Web and apps'],
        body: ['你可以直接使用网页版，或从官网下载区查看对应系统的可用安装包。在网页与客户端使用同一账号，进入同一个学习空间后，按该空间的授权访问课程和服务。', 'Use UniMind.ai on the web or check the download area for installers for your platform. Sign in with the same account, then open the same workspace to access its courses and services.'],
        steps: [
          ['下载区列出 macOS（Apple 芯片）、Windows（x64）和 Android（APK）入口。以对应选项显示的安装包和版本为准。', 'The download section lists macOS for Apple silicon, Windows x64, and an Android APK. Use the installer and version shown for the relevant option.'],
          ['使用当前账号登录后，先选择学习空间，再检查能否访问已授权课程。机构课程需要联网使用。', 'After signing in with your existing account, select a workspace and check that you can access the courses granted to you. Institution courses require an internet connection.'],
        ],
        link: [downloads, ['查看客户端版本', 'See available apps']],
      },
    ],
  },
];

export const enterpriseSteps: Entry[] = [
  { id: 'publish', title: ['上传并发布课程', 'Upload and publish courses'], body: ['按教学模块上传课程视频，检查语音转写和带出处的知识结构，确认内容后再发布。', 'Upload videos by teaching module. Review the transcripts and source-linked knowledge structure before publishing.'] },
  { id: 'access', title: ['按班次授权', 'Set access for each cohort'], body: ['用邀请码指定课程范围、领取人数和学习服务期限。学员用自己的账号加入，管理员在机构空间管理成员和查看用量。', 'Use invitations to set course access, enrollment limits, and service dates. Learners join with their own accounts, and administrators manage members and view usage in the institution workspace.'] },
  { id: 'learning', title: ['提供随课伴学', 'Support learning during lessons'], body: ['学员在播放页向小宇提问。小宇结合当前播放位置和可用讲稿解释，学员可随引用回看对应片段。', 'Learners ask Xiaoyu beside the player. Xiaoyu uses the current playback position and available transcript, and learners can follow citations to revisit the relevant segment.'] },
];

export const institutionChecklist: readonly [SiteText, SiteText][] = [
  [['开通机构空间', 'Set up the workspace'], ['具备企业服务资格的账号，在「机构与学习服务」点「创建机构」，填写学员会看到的机构名称。随后从「我管理的机构」进入「管理机构」。服务期限和机构学生名额以开通配置为准。', 'With an eligible account, choose Create institution under Institutions and learning services and enter the name learners will see. From Institutions I manage, open Manage institution. The enterprise setup determines the service dates and seat allowance.']],
  [['上传课程', 'Upload lessons'], ['在「课程与资料」点「上传课程」，填写所属模块并选择 MP4。单批可添加多个视频，总大小最多 200 MB。添加后，先在列表核对标题、模块和处理状态。', 'Choose Upload lessons under Courses and materials, enter a module, and select MP4 files. A batch can contain multiple videos up to 200 MB in total. Check their titles, modules, and processing status in the list.']],
  [['检查并发布', 'Review and publish'], ['等待转写和知识结构就绪。点「查看」，挑一段讲稿核对内容与视频，在「知识结构」确认主题及其讲稿来源。处理失败时可从课程行重试，通过检查后点「发布」。', 'Wait for the transcript and knowledge structure to finish. Open View, compare a transcript excerpt with the video, and check the topics and their sources under Knowledge structure. Retry failed processing from the course row, then choose Publish after review.']],
  [['创建邀请码', 'Create an invitation'], ['填学习服务名称，勾选已发布课程，再填最多领取人数、领取截止日期和学习服务结束日期。领取截止控制最晚何时加入，服务结束日期控制加入后能使用到何时。', 'Name the learning service, select published courses, and set the claim limit, claim deadline, and service end date. The deadline controls when learners can join. The end date controls how long they can use the service after joining.']],
  [['验收学员入口', 'Verify learner access'], ['复制开通通知，发给首批学员。请一位学员用自己的账号验证邀请码、核对课程与期限、确认加入，再切到机构空间打开一节课。管理员在「学生」页核对人数、课程范围和服务状态。', 'Copy the enrollment instructions and share them with the first cohort. Ask a learner to verify the code with their own account, review course access and dates, confirm, then switch workspaces and open a lesson. Check enrollment, courses, and status under Learners.']],
  [['管理后续服务', 'Manage access over time'], ['停用邀请码会停止新领取。要暂停已加入学员的服务，请在「学生」页针对该学员操作，之后可以恢复原有权限。到「服务用量」分别查看课程处理和学员使用情况。', 'Disable an invitation to stop new claims. To pause access for someone who has already joined, use their row under Learners, where you can also restore their original access. Check course processing and learner usage separately under Service usage.']],
];

export const architectureLayers: readonly [string, SiteText, SiteText][] = [
  ['L1', ['事实层', 'Facts'], ['保存版本化课程内容、学习事件和执行回执。', 'Stores versioned course content, learning events, and execution receipts.']],
  ['L2', ['状态层', 'State'], ['从事实构建知识结构、学习者状态和评测结果，保留来源版本。', 'Derives knowledge structures, learner state, and assessment results with references to source versions.']],
  ['L3', ['决策层', 'Decisions'], ['根据目标、约束和当前状态，编排教学策略与执行顺序。', 'Uses goals, constraints, and current state to plan teaching strategies and execution order.']],
  ['L4', ['视图层', 'Views'], ['按角色、权限和媒介，将下层结果投影为界面或交互组件。', 'Projects lower-layer results into interfaces or interactive components according to role, access, and medium.']],
];
