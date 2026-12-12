import { setupServer } from "msw/node";
import { handlers } from "../mocks/handlers";
import { liveHandlers } from "./liveApi";
import { deliveryHandlers } from "./liveDeliveries";
import { integrationHandlers } from "./liveIntegrations";
import { operationsHandlers } from "./liveOperations";
import { reviewHandlers } from "./liveReviews";

export { TEST_TOKEN, testMe } from "./liveApi";

// Live stand-ins first, then the dev mock layer (empty since M11) for endpoints the backend has not built.
export const server = setupServer(...liveHandlers, ...reviewHandlers, ...integrationHandlers, ...deliveryHandlers, ...operationsHandlers, ...handlers);
