// Exercise the production server protocol on one private loopback socket.
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.PrintWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;

public final class WorkerDispatch {
    public static void main(String[] args) throws Exception {
        dTMConfig.initConfig(args[0]);
        String work = args[1];
        // Supply two deterministic load samples without starting the load monitor.
        TestMachine a = TestMachine.get("worker-a");
        TestMachine b = TestMachine.get("worker-b");
        a.enable();
        b.enable();
        a.idlePercentage(100);
        b.idlePercentage(99);
        InetAddress local = InetAddress.getLoopbackAddress();
        try (ServerSocket listener = new ServerSocket(0, 1, local);
             Socket client = new Socket(local, listener.getLocalPort());
             Socket accepted = listener.accept()) {
            client.setSoTimeout(15000);
            RequestManager manager = new RequestManager(new Connection(accepted));
            manager.setDaemon(true);
            manager.start();
            PrintWriter submit = new PrintWriter(client.getOutputStream(), true);
            BufferedReader replies = new BufferedReader(new InputStreamReader(client.getInputStream()));
            submit.println("OPENGRP%fixture%2%Default%Linux%aarch64%null%0%" + work +
                           "/summary.log%native%None%" + work + "%contract%1");
            submit.println("RUN%Regression/alpha");
            submit.println("RUN%Regression/beta");
            submit.println("CLSGRP");
            TaskScheduler.createAndRun();
            try {
                // The real scheduler closes the stream after the group finishes.
                for (String line; (line = replies.readLine()) != null; )
                    System.out.println("REPLY " + line);
            } finally {
                TaskScheduler.pleaseStop();
                TaskScheduler.taskScheduler.join(3000);
            }
            if (TaskScheduler.hasPendingTasks() || a.hasTask() || b.hasTask() ||
                    TaskAssignment.taskCount() != 0 || TaskScheduler.taskScheduler.isAlive())
                throw new AssertionError("Group or worker is still occupied");
        }
    }
}
