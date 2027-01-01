/** Width available to the source selector and directory together. Never base the
 * next step on the space freed by the step itself. All widths are CSS pixels. */
export function albumHeaderLayout(room: number, sources: number, directory: number, icon: number) {
  if (room >= sources + directory) return 'full';
  if (room >= sources + icon) return 'icon';
  return 'dropdown';
}
