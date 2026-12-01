//! 一次性配对码：桌面端生成，IM 账号私聊机器人后发回来完成授权。

use rand::Rng;

use super::config::{now_secs, AdaptersConfig, PairedUser, PairingGrant};

pub const PAIRING_TTL_SECONDS: u64 = 60 * 60;
const FAILURE_WINDOW_SECONDS: u64 = 5 * 60;
const MAX_FAILURES: usize = 5;

pub fn create_grant(config: &mut AdaptersConfig) -> PairingGrant {
    let now = now_secs();
    // 重新生成后旧码立刻作废：只保留一枚未使用的有效码。
    config
        .pairings
        .retain(|grant| grant.used_by.is_some() && grant.expires_at > now);
    let mut rng = rand::thread_rng();
    let code = format!("{:06}", rng.gen_range(0..1_000_000));
    let grant = PairingGrant {
        code,
        created_at: now,
        expires_at: now + PAIRING_TTL_SECONDS,
        used_by: None,
    };
    config.pairings.push(grant.clone());
    grant
}

/// 校验并消费配对码。失败会记录限流窗口，返回给用户看的错误文案。
pub fn redeem_grant(
    config: &mut AdaptersConfig,
    platform: &str,
    user_id: &str,
    display_name: &str,
    code: &str,
) -> Result<PairedUser, String> {
    let now = now_secs();
    let failure_key = format!("{platform}:{user_id}");
    let recent = config
        .pairing_failures
        .entry(failure_key.clone())
        .or_default();
    recent.retain(|stamp| now.saturating_sub(*stamp) < FAILURE_WINDOW_SECONDS);
    if recent.len() >= MAX_FAILURES {
        return Err("配对尝试过于频繁，请 5 分钟后再试。".to_string());
    }

    let Some(grant) = config
        .pairings
        .iter_mut()
        .find(|grant| grant.code == code && grant.used_by.is_none() && grant.expires_at > now)
    else {
        recent.push(now);
        return Err("配对码无效或已过期，请在桌面端重新生成。".to_string());
    };

    grant.used_by = Some(format!("{platform}:{user_id}"));
    config.pairing_failures.remove(&failure_key);
    config
        .pairings
        .retain(|item| item.used_by.is_none() && item.expires_at > now);

    if let Some(existing) = config
        .paired_users
        .iter_mut()
        .find(|user| user.platform == platform && user.user_id == user_id)
    {
        existing.display_name = display_name.to_string();
        existing.paired_at = now;
        return Ok(existing.clone());
    }
    let user = PairedUser {
        platform: platform.to_string(),
        user_id: user_id.to_string(),
        display_name: display_name.to_string(),
        paired_at: now,
    };
    config.paired_users.push(user.clone());
    Ok(user)
}

pub fn revoke(config: &mut AdaptersConfig, platform: &str, user_id: &str) -> bool {
    let before = config.paired_users.len();
    config
        .paired_users
        .retain(|user| !(user.platform == platform && user.user_id == user_id));
    config
        .platforms
        .get_mut(platform)
        .map(|settings| settings.allowed_users.retain(|allowed| allowed != user_id));
    config.paired_users.len() != before
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config() -> AdaptersConfig {
        AdaptersConfig::default()
    }

    #[test]
    fn a_code_pairs_once() {
        let mut config = config();
        let grant = create_grant(&mut config);
        let user = redeem_grant(&mut config, "telegram", "7", "Seven", &grant.code).unwrap();
        assert_eq!(user.user_id, "7");
        assert!(config.is_paired("telegram", "7"));
        assert!(redeem_grant(&mut config, "telegram", "8", "Eight", &grant.code).is_err());
    }

    #[test]
    fn regenerating_invalidates_the_previous_code() {
        let mut config = config();
        let first = create_grant(&mut config);
        let second = create_grant(&mut config);
        assert!(redeem_grant(&mut config, "telegram", "7", "Seven", &first.code).is_err());
        assert!(redeem_grant(&mut config, "telegram", "7", "Seven", &second.code).is_ok());
    }

    #[test]
    fn five_failures_lock_the_user_for_a_while() {
        let mut config = config();
        for _ in 0..MAX_FAILURES {
            assert!(redeem_grant(&mut config, "telegram", "7", "Seven", "000000").is_err());
        }
        let grant = create_grant(&mut config);
        let error = redeem_grant(&mut config, "telegram", "7", "Seven", &grant.code).unwrap_err();
        assert!(error.contains("频繁"));
    }

    #[test]
    fn revoking_removes_aliases_too() {
        let mut config = config();
        let grant = create_grant(&mut config);
        redeem_grant(&mut config, "telegram", "7", "Seven", &grant.code).unwrap();
        assert!(revoke(&mut config, "telegram", "7"));
        assert!(!config.is_paired("telegram", "7"));
    }
}
