// Disposable Classic server. No remote workers or load daemon.
import java.net.*;

public final class AdminFixture {
    public static void main(String[] args) throws Exception {
        dTMConfig.initConfig(args[0]);
        java.util.Vector<String> request = new java.util.Vector<>(java.util.Arrays.asList(
            "fixture", "2", "Default:worker-a", "Linux", "x86_64", "null", "0", "log",
            "native", "None", "work", "job", "1"));
        try {
            new TaskGroup(new Connection(java.io.Writer.nullWriter()), request, User.get("fixture"));
            throw new AssertionError("Incompatible named worker accepted");
        } catch (Exception expected) {
            if (!expected.getMessage().contains("Primary pool is empty")) throw expected;
        }
        try (ServerSocket listener = new ServerSocket(6969, 8, InetAddress.getLoopbackAddress())) {
            System.out.println("READY");
            while (true) new RequestManager(new Connection(listener.accept())).start();
        }
    }
}
