ARG BUILD_FROM
FROM $BUILD_FROM

WORKDIR /app

# Install system deps
RUN apk add --no-cache jq

# Install Python deps
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy app
COPY src/ ./src/
COPY run.sh .
RUN chmod +x run.sh

CMD ["/app/run.sh"]
