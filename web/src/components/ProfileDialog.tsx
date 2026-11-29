import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { api } from "../api";
import type { User } from "../types";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

interface Props {
  user: User;
  notify: Notify;
  onUpdated: (user: User) => void;
  onClose: () => void;
}

export function ProfileDialog({ user, notify, onUpdated, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState(user.display_name);
  const [bio, setBio] = useState(user.bio ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [removeAvatar, setRemoveAvatar] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const node = dialog.current;
    node?.showModal();
    return () => node?.close();
  }, []);

  useEffect(() => {
    if (!file) {
      setPreview(null);
      return;
    }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function chooseAvatar(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0] ?? null;
    event.target.value = "";
    if (!selected) return;
    if (selected.size > 2 * 1024 * 1024) {
      notify("头像不能超过 2 MB");
      return;
    }
    if (!["image/png", "image/jpeg", "image/webp"].includes(selected.type)) {
      notify("请选择 PNG、JPEG 或 WebP 图片");
      return;
    }
    setFile(selected);
    setRemoveAvatar(false);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    try {
      let updated = await api.updateProfile({ display_name: name.trim(), bio: bio.trim() });
      if (file) updated = await api.uploadAvatar(file);
      else if (removeAvatar) updated = await api.deleteAvatar();
      onUpdated(updated);
      notify("个人资料已保存");
      dialog.current?.close();
    } catch (error) {
      // The text update may already have succeeded if the avatar request failed.
      void api.me().then(onUpdated).catch(() => undefined);
      notify(error instanceof Error ? error.message : "保存个人资料失败");
    } finally {
      setSaving(false);
    }
  }

  const avatar = removeAvatar ? null : preview ?? user.avatar_url;

  return (
    <dialog className="profile-dialog" ref={dialog} onClose={onClose} aria-labelledby="profile-dialog-title">
      <form onSubmit={save}>
        <div className="dialog-head">
          <div><span className="eyebrow">我的账户</span><h2 id="profile-dialog-title">个人资料</h2></div>
          <button className="icon-button" type="button" aria-label="关闭" onClick={() => dialog.current?.close()}><Icon name="close" size={16} /></button>
        </div>
        <div className="profile-avatar-editor">
          <div className="profile-avatar-preview">{avatar ? <img src={avatar} alt="当前头像" /> : <span>{name.slice(0, 2).toUpperCase()}</span>}</div>
          <div>
            <strong>头像</strong>
            <small>PNG、JPEG、WebP，最大 2 MB</small>
            <div className="profile-avatar-actions">
              <label className="button subtle">选择图片<input type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={chooseAvatar} disabled={saving} /></label>
              {(avatar || user.avatar_url) && <button className="button subtle" type="button" disabled={saving} onClick={() => { setFile(null); setRemoveAvatar(true); }}>移除头像</button>}
            </div>
          </div>
        </div>
        <label>姓名<input name="display_name" autoComplete="name" value={name} maxLength={160} required onChange={(event) => setName(event.target.value)} /></label>
        <label>邮箱<input value={user.email} readOnly aria-describedby="profile-email-note" /></label>
        <small id="profile-email-note" className="profile-field-note">邮箱由身份服务管理。</small>
        <label>个人简介<textarea name="bio" rows={4} maxLength={500} placeholder="介绍你的职责、专长或正在关注的领域" value={bio} onChange={(event) => setBio(event.target.value)} /></label>
        <div className="profile-char-count">{bio.length} / 500</div>
        <div className="dialog-actions"><button className="button subtle" type="button" onClick={() => dialog.current?.close()} disabled={saving}>取消</button><button className="button primary" type="submit" disabled={saving}>{saving ? "保存中…" : "保存资料"}</button></div>
      </form>
    </dialog>
  );
}
