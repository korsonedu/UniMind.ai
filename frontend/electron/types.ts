export interface QuickContext {
  source: 'desktop_selection' | 'desktop_deep_link';
  selected_text?: string;
  page_title?: string;
  page_url?: string;
}

export interface FloatingContext {
  text?: string;
  image?: string;
  quote?: string;
  quickContext?: QuickContext;
}
