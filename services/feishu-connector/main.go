// Feishu 实时入口：验签/AES 解密后把原始事件可靠投递到 ipx.feishu.events。
// 这里刻意不写业务与数据库逻辑；去重、问答、卡片与审批回写由
// services/feishu_connector/worker.py 消费队列完成。两者是生产/消费关系，
// 不是可互相替代的两种实现。
package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/larksuite/oapi-sdk-go/v3/event/dispatcher"
	"github.com/larksuite/oapi-sdk-go/v3/event/dispatcher/callback"
	larkim "github.com/larksuite/oapi-sdk-go/v3/service/im/v1"
	larkws "github.com/larksuite/oapi-sdk-go/v3/ws"
	"github.com/rabbitmq/amqp091-go"
)

const maxWebhookBody = 2 << 20

type eventEnvelope struct {
	Type      string `json:"type"`
	Challenge string `json:"challenge"`
	Token     string `json:"token"`
	Encrypt   string `json:"encrypt"`
	UUID      string `json:"uuid"`
	Header    struct {
		EventID   string `json:"event_id"`
		EventType string `json:"event_type"`
		Token     string `json:"token"`
	} `json:"header"`
}

type eventPublisher interface {
	Publish(context.Context, string, []byte) error
}

type rabbitPublisher struct {
	url      string
	queue    string
	mu       sync.Mutex
	conn     *amqp091.Connection
	channel  *amqp091.Channel
	confirms chan amqp091.Confirmation
}

func (p *rabbitPublisher) connectLocked() error {
	if p.channel != nil && !p.channel.IsClosed() && p.conn != nil && !p.conn.IsClosed() {
		return nil
	}
	if p.channel != nil {
		_ = p.channel.Close()
	}
	if p.conn != nil {
		_ = p.conn.Close()
	}
	conn, err := amqp091.Dial(p.url)
	if err != nil {
		return err
	}
	channel, err := conn.Channel()
	if err != nil {
		_ = conn.Close()
		return err
	}
	_, err = channel.QueueDeclare(p.queue, true, false, false, false, nil)
	if err != nil {
		_ = channel.Close()
		_ = conn.Close()
		return err
	}
	if err = channel.Confirm(false); err != nil {
		_ = channel.Close()
		_ = conn.Close()
		return err
	}
	p.conn, p.channel, p.confirms = conn, channel, channel.NotifyPublish(make(chan amqp091.Confirmation, 1))
	return nil
}

func (p *rabbitPublisher) Publish(ctx context.Context, eventID string, payload []byte) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if err := p.connectLocked(); err != nil {
		return err
	}
	if err := p.channel.PublishWithContext(ctx, "", p.queue, false, false, amqp091.Publishing{
		ContentType: "application/json", DeliveryMode: amqp091.Persistent,
		MessageId: eventID, Timestamp: time.Now().UTC(), Body: payload,
	}); err != nil {
		return err
	}
	select {
	case confirmation, ok := <-p.confirms:
		if !ok || !confirmation.Ack {
			return errors.New("RabbitMQ did not confirm event persistence")
		}
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func verifySignature(timestamp, nonce, encryptKey string, body []byte, signature string) bool {
	if timestamp == "" || nonce == "" || encryptKey == "" || signature == "" {
		return false
	}
	content := append([]byte(timestamp+nonce+encryptKey), body...)
	digest := sha256.Sum256(content)
	expected := hex.EncodeToString(digest[:])
	return subtle.ConstantTimeCompare([]byte(strings.ToLower(expected)), []byte(strings.ToLower(signature))) == 1
}

func decryptEvent(ciphertext, encryptKey string) ([]byte, error) {
	encoded, err := base64.StdEncoding.DecodeString(ciphertext)
	if err != nil {
		return nil, fmt.Errorf("decode event ciphertext: %w", err)
	}
	if len(encoded) < aes.BlockSize*2 || (len(encoded)-aes.BlockSize)%aes.BlockSize != 0 {
		return nil, errors.New("invalid AES-CBC event ciphertext length")
	}
	key := sha256.Sum256([]byte(encryptKey))
	block, err := aes.NewCipher(key[:])
	if err != nil {
		return nil, err
	}
	iv, encrypted := encoded[:aes.BlockSize], encoded[aes.BlockSize:]
	plain := make([]byte, len(encrypted))
	cipher.NewCBCDecrypter(block, iv).CryptBlocks(plain, encrypted)
	padding := int(plain[len(plain)-1])
	if padding == 0 || padding > aes.BlockSize || padding > len(plain) {
		return nil, errors.New("invalid AES-CBC padding")
	}
	for _, value := range plain[len(plain)-padding:] {
		if int(value) != padding {
			return nil, errors.New("invalid AES-CBC padding")
		}
	}
	return plain[:len(plain)-padding], nil
}

func eventID(envelope eventEnvelope) string {
	if envelope.Header.EventID != "" {
		return envelope.Header.EventID
	}
	return envelope.UUID
}

func eventHandler(publisher eventPublisher, verificationToken, encryptKey string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
			return
		}
		body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxWebhookBody))
		if err != nil {
			http.Error(w, "invalid request body", http.StatusRequestEntityTooLarge)
			return
		}
		var envelope eventEnvelope
		if err := json.Unmarshal(body, &envelope); err != nil {
			http.Error(w, "invalid event envelope", http.StatusBadRequest)
			return
		}
		if envelope.Type == "url_verification" {
			if verificationToken == "" || subtle.ConstantTimeCompare([]byte(envelope.Token), []byte(verificationToken)) != 1 {
				http.Error(w, "invalid verification token", http.StatusUnauthorized)
				return
			}
			writeJSON(w, http.StatusOK, map[string]string{"challenge": envelope.Challenge})
			return
		}
		if encryptKey != "" {
			if !verifySignature(r.Header.Get("X-Lark-Request-Timestamp"), r.Header.Get("X-Lark-Request-Nonce"), encryptKey, body, r.Header.Get("X-Lark-Signature")) {
				http.Error(w, "invalid event signature", http.StatusUnauthorized)
				return
			}
			timestamp, parseErr := time.ParseDuration(r.Header.Get("X-Lark-Request-Timestamp") + "s")
			if parseErr != nil || time.Since(time.Unix(int64(timestamp.Seconds()), 0)) > 5*time.Minute || time.Until(time.Unix(int64(timestamp.Seconds()), 0)) > 5*time.Minute {
				http.Error(w, "event timestamp is outside the accepted window", http.StatusUnauthorized)
				return
			}
			if envelope.Encrypt == "" {
				http.Error(w, "encrypted event payload is missing", http.StatusBadRequest)
				return
			}
			body, err = decryptEvent(envelope.Encrypt, encryptKey)
			if err != nil {
				http.Error(w, "could not decrypt event", http.StatusBadRequest)
				return
			}
		} else {
			token := envelope.Token
			if token == "" {
				token = envelope.Header.Token
			}
			if verificationToken == "" || subtle.ConstantTimeCompare([]byte(token), []byte(verificationToken)) != 1 {
				http.Error(w, "invalid verification token", http.StatusUnauthorized)
				return
			}
		}
		var event eventEnvelope
		if err := json.Unmarshal(body, &event); err != nil {
			http.Error(w, "invalid event payload", http.StatusBadRequest)
			return
		}
		id := eventID(event)
		if id == "" && r.URL.Path == "/webhook/card-actions" {
			digest := sha256.Sum256(body)
			id = hex.EncodeToString(digest[:])
		}
		if id == "" {
			http.Error(w, "event id is required", http.StatusBadRequest)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 2200*time.Millisecond)
		defer cancel()
		if err := publisher.Publish(ctx, id, body); err != nil {
			log.Printf("event enqueue failed event_id=%s: %v", id, err)
			http.Error(w, "event queue unavailable", http.StatusServiceUnavailable)
			return
		}
		if r.URL.Path == "/webhook/card-actions" {
			writeJSON(w, http.StatusOK, map[string]any{})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"code": 0, "msg": "success"})
	}
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

func publishWebSocketMessage(ctx context.Context, publisher eventPublisher, event *larkim.P2MessageReceiveV1) error {
	if event == nil || event.EventV2Base == nil || event.EventV2Base.Header == nil || event.EventV2Base.Header.EventID == "" {
		return errors.New("Feishu websocket event id is required")
	}
	body, err := json.Marshal(event)
	if err != nil {
		return fmt.Errorf("encode Feishu websocket event: %w", err)
	}
	publishCtx, cancel := context.WithTimeout(ctx, 2200*time.Millisecond)
	defer cancel()
	return publisher.Publish(publishCtx, event.EventV2Base.Header.EventID, body)
}

func publishWebSocketCardAction(ctx context.Context, publisher eventPublisher, event *callback.CardActionTriggerEvent) error {
	if event == nil || event.EventV2Base == nil || event.EventV2Base.Header == nil || event.EventV2Base.Header.EventID == "" {
		return errors.New("Feishu websocket card action event id is required")
	}
	body, err := json.Marshal(event)
	if err != nil {
		return fmt.Errorf("encode Feishu websocket card action: %w", err)
	}
	publishCtx, cancel := context.WithTimeout(ctx, 2200*time.Millisecond)
	defer cancel()
	return publisher.Publish(publishCtx, event.EventV2Base.Header.EventID, body)
}

func startWebSocket(publisher eventPublisher, appID, appSecret string) {
	if appID == "" || appSecret == "" {
		log.Fatal("FEISHU_APP_ID and FEISHU_APP_SECRET are required in websocket mode")
	}
	handler := dispatcher.NewEventDispatcher("", "").
		OnP2MessageReceiveV1(func(ctx context.Context, event *larkim.P2MessageReceiveV1) error {
			eventID := ""
			if event != nil && event.EventV2Base != nil && event.EventV2Base.Header != nil {
				eventID = event.EventV2Base.Header.EventID
			}
			log.Printf("websocket message event received event_id=%s", eventID)
			if err := publishWebSocketMessage(ctx, publisher, event); err != nil {
				log.Printf("websocket event enqueue failed: %v", err)
				return err
			}
			return nil
		}).
		OnP2CardActionTrigger(func(ctx context.Context, event *callback.CardActionTriggerEvent) (*callback.CardActionTriggerResponse, error) {
			if err := publishWebSocketCardAction(ctx, publisher, event); err != nil {
				log.Printf("websocket card action enqueue failed: %v", err)
				return nil, err
			}
			return &callback.CardActionTriggerResponse{}, nil
		})
	client := larkws.NewClient(appID, appSecret, larkws.WithEventHandler(handler))
	go func() {
		log.Printf("Feishu websocket connector starting")
		if err := client.Start(context.Background()); err != nil {
			log.Fatalf("Feishu websocket connector stopped: %v", err)
		}
	}()
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "healthcheck" {
		response, err := http.Get("http://127.0.0.1:8085/health")
		if err != nil || response.StatusCode != http.StatusOK {
			os.Exit(1)
		}
		_ = response.Body.Close()
		return
	}
	queue := env("FEISHU_QUEUE", "ipx.feishu.events")
	publisher := &rabbitPublisher{url: env("RABBITMQ_URL", "amqp://ipx:ipx-local-change-me@rabbitmq:5672/"), queue: queue}
	for attempt := 0; ; attempt++ {
		publisher.mu.Lock()
		err := publisher.connectLocked()
		publisher.mu.Unlock()
		if err == nil {
			break
		}
		if attempt >= 30 {
			log.Fatalf("could not connect to RabbitMQ: %v", err)
		}
		log.Printf("waiting for RabbitMQ: %v", err)
		time.Sleep(time.Second)
	}
	if strings.EqualFold(env("FEISHU_EVENT_MODE", "webhook"), "websocket") {
		startWebSocket(publisher, os.Getenv("FEISHU_APP_ID"), os.Getenv("FEISHU_APP_SECRET"))
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "service": "ipx-feishu-connector"})
	})
	mux.HandleFunc("POST /webhooks/feishu/events", eventHandler(publisher, os.Getenv("FEISHU_VERIFICATION_TOKEN"), os.Getenv("FEISHU_ENCRYPT_KEY")))
	mux.HandleFunc("POST /webhook/card-actions", eventHandler(publisher, os.Getenv("FEISHU_VERIFICATION_TOKEN"), os.Getenv("FEISHU_ENCRYPT_KEY")))
	server := &http.Server{Addr: env("FEISHU_CONNECTOR_ADDR", ":8085"), Handler: mux, ReadHeaderTimeout: time.Second, ReadTimeout: 2500 * time.Millisecond, WriteTimeout: 2500 * time.Millisecond, IdleTimeout: 30 * time.Second}
	log.Printf("Feishu event connector listening on %s", server.Addr)
	log.Fatal(server.ListenAndServe())
}

func env(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}
