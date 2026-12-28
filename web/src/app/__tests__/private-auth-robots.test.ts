import { metadata as forgotMetadata } from "@/app/forgot-password/page";
import { metadata as updateMetadata } from "@/app/update-password/page";

jest.mock("@/components/AuthScreen", () => ({
  __esModule: true,
  default: () => null,
}));

test.each([forgotMetadata, updateMetadata])(
  "password recovery pages are explicitly excluded from indexing",
  (metadata) => {
    expect(metadata.robots).toEqual({ index: false, follow: false });
  },
);
