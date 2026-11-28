package main

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	larkevent "github.com/larksuite/oapi-sdk-go/v3/event"
	"github.com/larksuite/oapi-sdk-go/v3/event/dispatcher/callback"
	larkim "github.com/larksuite/oapi-sdk-go/v3/service/im/v1"
)

type fakePublisher struct {
	id   string
	body []byte
	err  error
}

func TestWebSocketMessageEnqueue(t *testing.T) {
	publisher := &fakePublisher{}
	event := &larkim.P2MessageReceiveV1{
		EventV2Base: &larkevent.EventV2Base{Header: &larkevent.EventHeader{
			EventID: "ws-event-1", EventType: "im.message.receive_v1",
		}},
	}
	if err := publishWebSocketMessage(context.Background(), publisher, event); err != nil {
		t.Fatal(err)
	}
	if publisher.id != "ws-event-1" || !bytes.Contains(publisher.body, []byte(`"event_id":"ws-event-1"`)) {
		t.Fatalf("websocket event was not enqueued: id=%s body=%s", publisher.id, publisher.body)
	}
}

func TestWebSocketCardActionEnqueue(t *testing.T) {
	publisher := &fakePublisher{}
	event := &callback.CardActionTriggerEvent{
		EventV2Base: &larkevent.EventV2Base{Header: &larkevent.EventHeader{
			EventID: "ws-card-1", EventType: "card.action.trigger",
		}},
		Event: &callback.CardActionTriggerRequest{
			Operator: &callback.Operator{OpenID: "ou_approver"},
			Action:   &callback.CallBackAction{Value: map[string]interface{}{"decision": "APPROVED"}},
		},
	}
	if err := publishWebSocketCardAction(context.Background(), publisher, event); err != nil {
		t.Fatal(err)
	}
	if publisher.id != "ws-card-1" || !bytes.Contains(publisher.body, []byte(`"decision":"APPROVED"`)) {
		t.Fatalf("websocket card action was not enqueued: id=%s body=%s", publisher.id, publisher.body)
	}
}

func (p *fakePublisher) Publish(_ context.Context, id string, body []byte) error {
	p.id, p.body = id, append([]byte(nil), body...)
	return p.err
}

func signedBody(timestamp, nonce, key string, body []byte) string {
	input := append([]byte(timestamp+nonce+key), body...)
	digest := sha256.Sum256(input)
	return hex.EncodeToString(digest[:])
}

func TestVerifySignatureAndDecryptEvent(t *testing.T) {
	timestamp, nonce, key := "1800000000", "nonce", "encrypt-key"
	body := []byte(`{"type":"event"}`)
	if !verifySignature(timestamp, nonce, key, body, signedBody(timestamp, nonce, key, body)) {
		t.Fatal("signature was rejected")
	}
	if verifySignature(timestamp, nonce, key, []byte("tampered"), signedBody(timestamp, nonce, key, body)) {
		t.Fatal("tampered event was accepted")
	}

	plain := []byte(`{"header":{"event_id":"event-1"}}`)
	pad := aes.BlockSize - len(plain)%aes.BlockSize
	plain = append(plain, bytes.Repeat([]byte{byte(pad)}, pad)...)
	keyHash := sha256.Sum256([]byte(key))
	block, err := aes.NewCipher(keyHash[:])
	if err != nil {
		t.Fatal(err)
	}
	iv := make([]byte, aes.BlockSize)
	if _, err := rand.Read(iv); err != nil {
		t.Fatal(err)
	}
	ciphertext := make([]byte, len(plain))
	cipher.NewCBCEncrypter(block, iv).CryptBlocks(ciphertext, plain)
	encoded := base64.StdEncoding.EncodeToString(append(iv, ciphertext...))
	decoded, err := decryptEvent(encoded, key)
	if err != nil {
		t.Fatal(err)
	}
	if string(decoded) != `{"header":{"event_id":"event-1"}}` {
		t.Fatalf("unexpected plaintext: %s", decoded)
	}
}

func TestFeishuChallengeAndEventEnqueue(t *testing.T) {
	publisher := &fakePublisher{}
	handler := eventHandler(publisher, "verify-token", "")
	challenge := httptest.NewRequest(http.MethodPost, "/webhooks/feishu/events", bytes.NewBufferString(`{"type":"url_verification","token":"verify-token","challenge":"abc"}`))
	challengeResult := httptest.NewRecorder()
	handler.ServeHTTP(challengeResult, challenge)
	var challengeBody map[string]string
	if err := json.Unmarshal(challengeResult.Body.Bytes(), &challengeBody); err != nil {
		t.Fatal(err)
	}
	if challengeResult.Code != http.StatusOK || challengeBody["challenge"] != "abc" {
		t.Fatalf("challenge failed: %d %s", challengeResult.Code, challengeResult.Body)
	}

	event := []byte(`{"token":"verify-token","uuid":"evt-2","header":{"event_id":"evt-2","event_type":"im.message.receive_v1"}}`)
	request := httptest.NewRequest(http.MethodPost, "/webhooks/feishu/events", bytes.NewReader(event))
	result := httptest.NewRecorder()
	handler.ServeHTTP(result, request)
	if result.Code != http.StatusOK || publisher.id != "evt-2" || !bytes.Equal(publisher.body, event) {
		t.Fatalf("event was not enqueued: status=%d id=%s body=%s", result.Code, publisher.id, result.Body)
	}
}

func TestCardCallbackUsesVerifiedOperatorEvent(t *testing.T) {
	publisher := &fakePublisher{}
	handler := eventHandler(publisher, "verify-token", "")
	card := []byte(`{"header":{"token":"verify-token","event_type":"card.action.trigger","event_id":"card-1"},"event":{"operator":{"open_id":"ou_admin"},"action":{"value":{"approval_id":"approval-1","decision":"APPROVED"}}}}`)
	request := httptest.NewRequest(http.MethodPost, "/webhook/card-actions", bytes.NewReader(card))
	result := httptest.NewRecorder()
	handler.ServeHTTP(result, request)
	if result.Code != http.StatusOK || publisher.id != "card-1" {
		t.Fatalf("card callback was not enqueued: %d %s", result.Code, result.Body)
	}
	request = httptest.NewRequest(http.MethodPost, "/webhook/card-actions", bytes.NewReader(card))
	request.Header.Set("X-Lark-Signature", "forged")
	secure := eventHandler(publisher, "verify-token", "encrypt-key")
	denied := httptest.NewRecorder()
	secure.ServeHTTP(denied, request)
	if denied.Code != http.StatusUnauthorized {
		t.Fatalf("unsigned callback was accepted: %d", denied.Code)
	}
}
