/** Full page navigation. Kept in one place so components stay testable. */
export function navigate(url: string): void {
  window.location.assign(url);
}
