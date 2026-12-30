# Frontend build for Omni SvelteKit application
FROM node:24-alpine AS builder

WORKDIR /app

# Copy package files
COPY package*.json ./

# Install dependencies
RUN npm ci

# Copy source code
COPY . .

# Build the application
RUN npm run build

# Production stage
FROM node:24-alpine AS runtime

WORKDIR /app

# Port argument with default value
ARG WEB_PORT=3000

# Copy package files for production dependencies
COPY package*.json ./

# Install only production dependencies
RUN npm ci --only=production && npm cache clean --force

# Copy built application from builder stage
COPY --from=builder /app/build ./build
COPY --from=builder /app/static ./static

# The release this image was built from, such as v1.2.3. Empty on branch builds.
ARG OMNI_VERSION
ENV OMNI_BUILD_VERSION=$OMNI_VERSION

# Start the application
CMD ["node", "build"]
