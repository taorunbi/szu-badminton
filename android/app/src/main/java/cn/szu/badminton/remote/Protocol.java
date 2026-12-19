package cn.szu.badminton.remote;

import java.net.URI;
import java.util.Locale;
import java.util.Base64;
import java.security.MessageDigest;
import java.security.SecureRandom;

/** 不依赖Android框架的协议规则，可在主机JVM直接验证。 */
public final class Protocol {
    private Protocol() {}
    public static String baseUrl(String input) {
        try {
            URI u=new URI(input.trim());String host=u.getHost();
            if(!"https".equals(u.getScheme())||host==null||u.getUserInfo()!=null||u.getQuery()!=null||u.getFragment()!=null
                ||(u.getPort()!=-1&&u.getPort()!=443)||!(u.getPath().isEmpty()||"/".equals(u.getPath()))
                ||!host.matches("[a-zA-Z0-9-]+\\.ngrok-free\\.(app|dev)"))return null;
            return "https://"+host.toLowerCase(Locale.ROOT);
        } catch(Exception ignored){return null;}
    }
    public static boolean canPair(boolean available,long expires,long blockedUntil,long now) {
        return available&&expires>now&&blockedUntil<=now;
    }
    public static String paymentText(long remaining) {
        return remaining<=0?"支付时限已到，等待学校核验":String.format(Locale.ROOT,"%02d:%02d",remaining/60,remaining%60);
    }
    /** 学校日期和时间统一使用北京时间，不能直接截取UTC字符串。 */
    public static String paymentDeadlineText(String value) {
        try {
            return java.time.OffsetDateTime.parse(value)
                .atZoneSameInstant(java.time.ZoneId.of("Asia/Shanghai"))
                .format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss"));
        } catch (Exception ignored) { return "待学校核验"; }
    }
    public static String nonce() {
        byte[] value=new byte[32];new SecureRandom().nextBytes(value);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(value);
    }
    public static String challenge(String verifier) {
        try{return Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(java.nio.charset.StandardCharsets.US_ASCII)));}
        catch(Exception error){throw new IllegalStateException("PKCE unavailable");}
    }
}
