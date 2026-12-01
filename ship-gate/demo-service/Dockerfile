# Mock base image. This tag is a fixture id, not a claim that a public
# registry digest is vulnerable. The match is driven by jdk-image-manifest.json.
# Tag verified 29 Nov 2026 via Docker Hub
# https://hub.docker.com/v2/repositories/library/eclipse-temurin/tags/21.0.9_10-jdk
# HTTP 200. amd64 digest sha256:10f263b4b053dddab217626b3607dfdb541830e5fc4d6c5d9bbade31707dd45b
# The image was not pulled. Advisory match is the local High record, not OSV.
FROM eclipse-temurin:21.0.9_10-jdk

WORKDIR /app
COPY package.json package-lock.json ./
COPY src ./src
CMD ["node", "src/payments/charge.js"]
