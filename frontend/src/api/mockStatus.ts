// Whether the dev-only MSW layer was started (src/main.tsx). Used only to show a global
// notice; per-section "mock data" banners come from the response header itself.
let active = false;
export const setMockLayerActive = (v: boolean) => {
  active = v;
};
export const isMockLayerActive = () => active;
