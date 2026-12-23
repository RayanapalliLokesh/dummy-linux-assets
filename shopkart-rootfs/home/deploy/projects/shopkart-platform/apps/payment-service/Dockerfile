# syntax=docker/dockerfile:1.7
FROM --platform=$BUILDPLATFORM golang:1.23-alpine AS build
ARG TARGETOS TARGETARCH
WORKDIR /src
COPY go.mod ./
RUN go mod download
COPY . .
RUN --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 GOOS=$TARGETOS GOARCH=$TARGETARCH go build -ldflags="-s -w" -o /out/payment-service .

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/payment-service /payment-service
EXPOSE 8080
ENTRYPOINT ["/payment-service"]
