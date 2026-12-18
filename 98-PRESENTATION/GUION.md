# Script: SimCloud presentation

One script per slide of `SIMCLOUD.html`. **[→]** means press the right arrow: the next step of the slide appears. Each slide only moves to the next one when all its steps are shown.

Rough timing: about 1 minute per slide, so 20–25 minutes before the demo.

---

## Miquel: logging in

### 1 · SimCloud
*(The slide plays by itself: the cursor opens the SimCloud icon and the browser loads the page.)*

> Imagine it is your first day in a robotics lab. You have a normal laptop, without a GPU, and you need Gazebo, ROS 2 and a robot to try things on. With SimCloud you open a web page, or this icon on your desktop, and that is all you install. Today we follow one user, Ana, from that first click to a robot moving in the cloud. At every step we show where her data goes.

### 2 · First, who are you?
*(The name and password type themselves.)*

> The first thing Ana sees is the login. She types her name and her password.
> **[→]** If she is new, the same form creates an account. Just the second tab.
> **[→]** And it is one account for everything: the console, the desktops and the trainings. She presses "Entrar".

### 3 · Where the password goes
> So what happens when she presses it? Follow the blue dot.
> **[→]** The browser sends name and password over HTTPS to our web application.
> **[→]** The web app does not check anything itself: it forwards them to simcloud-api, the user service I built in Quarkus.
> **[→]** simcloud-api looks for Ana in PostgreSQL…
> **[→]** …and gets back the BCrypt hash. We never store the password in clear.
> **[→]** If the password matches the hash…
> **[→]** …simcloud-api signs a JWT, valid for 24 hours.
> **[→]** The web app keeps it in an httpOnly cookie. That means no script on the page can read the token: if someone injects JavaScript, the token is still safe.

### 4 · The pass: a signed JWT
> This is the pass Ana carries. It has three parts.
> **[→]** A header with the algorithm, RS256.
> **[→]** The payload: who she is, "upn: ana", and until when, 24 hours.
> **[→]** And the signature, made with a private key that only simcloud-api has. Anyone can check it with the public key, but nobody can forge it.
> **[→]** So the server keeps no session at all: the token itself is the proof.

### 5 · Everyone sees only their own
> Many users share the same server, so the last piece is multi-tenancy. The API follows the Resource, DAO, Entity pattern from class.
> **[→]** When Ana asks for her sessions, the DAO adds "WHERE owner = the user in the token". She gets rows 0 and 2, hers, never Bob's.
> **[→]** And if Bob asks directly for session 0, which is Ana's, he gets a 404. For him it does not exist. Now Ana is in, and Lucía shows you what she sees.

---

## Lucía: the console

### 6 · The console
> This is the console, a React application with five views.
> *(Infrastructure is highlighted.)* Infrastructure: free GPU memory, active sessions and the state of each machine, refreshed every three seconds.
> **[→]** The catalogue: eleven environments, with filters and search.
> **[→]** The active studio, where you work: the remote desktop, the ROS 2 commands ready to copy, and the live events.
> **[→]** The workspace: your saved files, the hours you used and your history.
> **[→]** And the trainings, with the learning curve live. Jorge comes back to this one later.

### 7 · Behind the console
> How does the console get its data? It only talks to one place: our web app, over HTTPS, every three seconds.
> The web app asks simcloud-api for accounts and owners, and the orchestrator for sessions and GPUs. simcloud-api is also the one that asks the orchestrator to create sessions.
> **[→]** When something changes, the orchestrator pushes a signed event to the web app, for example "session running".
> **[→]** And this is important: the browser never reaches the orchestrator. The secrets stay in the web app.
> **[→]** That gives us a clean split: the server knows nothing about accounts or interface, the web side knows nothing about Docker or GPUs, and they only talk through one REST contract.

### 8 · Pick a robot, press Launch
> Ana picks a robot: the Unitree Go2 in a park.
> **[→]** Before launching, the console shows exactly what it will reserve: CPUs, RAM and GPU memory.
> **[→]** She presses Launch. From here the server takes over, and Guillem explains what happens.

---

## Guillem: the session

### 9 · One click, one container
> One click becomes one container. Let's follow it.
> **[→]** The browser tells the web app: launch go2-park.
> **[→]** The web app calls simcloud-api with Ana's JWT, so we know it is her.
> **[→]** simcloud-api asks the orchestrator for a session, with a service token.
> **[→]** The orchestrator checks: does it fit, and where does it go? Next slide.
> **[→]** It starts the container and writes its route in the proxy.
> **[→]** When it is ready, it sends the event "session.running"…
> **[→]** …and the console shows it as ready. On our real server this takes 15 to 17 seconds.

### 10 · Does it fit? Where?
> First, admission control.
> **[→]** Session A fits on the main server.
> **[→]** Session B too. CPU and RAM are reserved per container.
> **[→]** Session C does not fit: there is no RAM left.
> **[→]** So the orchestrator sends it to the extra GPU machine, the one with the most free RAM.
> **[→]** GPU memory cannot be limited per container on our card, so we read it from the driver and keep a 1 GB margin. If there is no room anywhere, the session waits in a queue or is refused with the reason.

### 11 · Inside the session image
> What is inside that container? The image sim-desktop, built once and started for every user.
> The base is Ubuntu 24.04 with an NVIDIA desktop streamed by Selkies.
> **[→]** On top, ROS 2 Jazzy, Gazebo Harmonic and RViz 2.
> **[→]** Stonefish, compiled from source, for underwater robots.
> **[→]** A Zenoh router with its own username and password for each session.
> **[→]** Hardening: the user cannot become root, there are no kernel capabilities and a limit of 4,096 processes.
> **[→]** And ~/workspace, the only folder that persists between sessions.
> **[→]** The geoinformatics image shares the same desktop base. Matteo shows it later.

### 12 · Opening the desktop, safely
> Now Ana opens the desktop, and she never sees a password.
> **[→]** She clicks "Open desktop".
> **[→]** The web app asks for a link, and the owner is checked.
> **[→]** She gets a single-use link that expires in 2 minutes.
> **[→]** She opens it at the proxy, Traefik…
> **[→]** …which exchanges it with the orchestrator…
> **[→]** …and gives her a signed cookie.
> **[→]** From now on, every request carries that cookie…
> **[→]** …and the proxy asks the orchestrator if it is still valid…
> **[→]** …and then shows the desktop.
> **[→]** A forged cookie is rejected, and so is a reused link.

### 13 · Only pixels travel
> The desktop reaches the browser as WebRTC video. Only pixels travel; the simulation stays on the server's GPU.
> On the local network it goes directly.
> **[→]** If there is no direct path, our TURN relay forwards it.
> **[→]** From the Internet, Cloudflare's TURN does it.
> **[→]** We tested it from a phone on mobile data.

### 14 · Your ROS 2 nodes, inside the session
> And this is the part I like most. Ana can run ROS 2 nodes on her own laptop and connect them to the robot in the cloud.
> Her laptop connects through the proxy, at port 41000 plus her session number, to her session's Zenoh router. She sends /go2/cmd_vel, and the odometry and laser scan come back.
> **[→]** But the session cannot go out. The egress firewall blocks every connection it tries to start, to the Internet or to our network.
> **[→]** And other users have their own router and password, so nobody reads someone else's topics.

### 15 · We watch what it consumes
> One last thing on my side: how we, the administrators, see what the platform consumes. This is Grafana. Users never see it; it is for us.
> Prometheus collects metrics from three places: the orchestrator, every container and the machine itself.
> The first view is the server: sessions running, free slots, GPU memory, RAM, CPU, disk, temperature and network.
> **[→]** The second is per session: what each one uses in CPU, RAM, GPU memory and network. Here you see five sessions of a training job running at the same time.
> **[→]** And the third is per user: the minutes each person and each environment have used. This is the "measured service" of the NIST definition. Now Jorge explains what Ana gets inside.

---

## Jorge: the robotics environment

### 16 · Day one at a robotics company
> Think of a new engineer at a robotics company. On a laptop, the first days look like this. *(The checklist fills itself.)* Install Ubuntu, match the NVIDIA driver, ROS 2, Gazebo, MoveIt, Nav2, compile Stonefish, configure the middleware… and at the end, "it works on my machine", but not on your colleague's.
> **[→]** With SimCloud: log in, launch, work. In 15 seconds, with the same versions as the rest of the team.

### 17 · Already installed
> These are the robotics layers that come with sim-desktop, on top of the base Guillem showed.
> **[→]** To simulate: Gazebo Harmonic and Stonefish.
> **[→]** To see: RViz 2, PlotJuggler and rqt.
> **[→]** To manipulate: MoveIt 2.
> **[→]** To navigate: Nav2 and slam_toolbox.
> **[→]** To control: ros2_control.
> **[→]** And to connect: Zenoh. Nothing to install and nothing to configure.

### 18 · Worlds ready to drive
> And not just tools: worlds ready to drive. From Gazebo shapes for a first look, to a wheeled robot, sensors, the Unitree Go2 and G1, and the BlueROV2 in a mussel farm in Stonefish.
> **[→]** Each world is described in a YAML file: its resources, its ROS topics, its image.
> **[→]** So adding a new world is one YAML file. No code.

### 19 · One image, the whole team
> The key idea: one pinned image for everyone.
> **[→]** The new hire on day one…
> **[→]** …an intern with a laptop without a GPU…
> **[→]** …a teammate, with exactly the same versions…
> **[→]** …or the teacher, in the same lab.
> **[→]** Containers come and go, but each person's work stays in their own ~/workspace.

### 20 · From driving a robot to training one
*(When it opens you see 4 actors, the S3 store and the learner, with the dots moving.)*

> So far we have driven robots by hand. The next step is to let the robot **learn by itself**. That is reinforcement learning: the robot tries a movement, gets a reward if it gets closer to the goal, and slowly learns what works.
>
> Our example is the arm of a Unitree G1 humanoid, in MuJoCo, learning to touch a random point in space. The problem is that it needs **millions of tries**, and simulating them is the slow part.
>
> So we split the work into a **distributed training job**, with two roles.
> On the left, the **actors**. Each actor is a container running its own copy of the simulation. It tries movements with the current policy and uploads what happened (the states, the actions and the rewards). That is the blue flow.
> On the right, the **learner**: one container that reads that experience, trains the neural network with PPO, and publishes a **new version of the policy**, the green flow. Every actor downloads it and keeps trying with the improved version.
>
> In the middle there is an **S3 store**. S3 is the standard API for object storage in the cloud: you put and get files in buckets over HTTP. Amazon created it, and today many products speak it. We run **RustFS**, an open-source S3 server, in a container on our own server. Because it is standard S3, we could switch to Amazon S3 just by changing the address and the keys.
>
> And this is the important design decision: **actors and learner never talk to each other**. They only read and write files in that store. They are decoupled.

> **[→]** And that decoupling gives us elasticity. Here four more actors join while it is training, and nothing has to be restarted. Actors can come and go at any time, and you choose how many from the console.

> **[→]** It also makes the job **preemptible**. After every iteration the learner saves a checkpoint in the store. If you pause the job, its CPUs are freed for other users; when you resume it, it continues from exactly the same point. This is the same idea as the spot instances of the big clouds.

### 21 · A G1 learns to reach, in minutes
> **[→]** Does it pay off to add actors? Yes: with one actor we simulate about 3,100 steps per second, and with eight, more than 10,000.

> **[→]** But look: eight actors are not eight times faster, only about three. The simulation is shared among the actors, but the network update is done by one learner, and that part does not shrink when we add actors. That fixed part limits the total speed-up. That is **Amdahl's law**, which we saw in the course.

> **[→]** This is the real learning curve, with eight actors. At the beginning the arm moves almost at random and the success is zero. Then it starts to understand the task and the curve goes up quickly.

> **[→]** After 3.5 million steps, about seven minutes, we test the final policy on 100 targets it has never seen, and it reaches **90% success**. And when the job ends, the console shows a video of the robot and lets you download the trained model.
>
> So the same platform that gives you a desktop on day one can also train your robot. Now Matteo shows that it works for a very different field too.

---

## Matteo: geoinformatics

### 22 · Same desktop, other science
> The same desktop works for other science. geo-desktop uses satellite images instead of robots.
> On the same Selkies base:
> **[→]** PyTorch with CUDA,
> **[→]** TorchGeo and YOLO11,
> **[→]** QGIS and rasterio,
> **[→]** and JupyterLab, which opens the notebook as soon as the session starts.

### 23 · Four spaces, data inside
> There are four ready spaces: land use classification with a ResNet on 27,000 EuroSAT tiles, object detection in aerial images with YOLO11, temperature forecasting with an LSTM, and a workbench for your own data.
> **[→]** One detail: training on the GPU counts as use. If the notebook is training…
> **[→]** …and you close the tab, the session is not stopped as idle. It is kept until its maximum duration.
> **[→]** And since sessions have no Internet, all the data and weights are inside the image, downloaded when it is built.

---

## All: closing

### 24 · The whole path
*(Each speaker can say their own line.)*

> This is everything we have seen, as one picture.
> **[→]** Miquel: accounts and the JWT.
> **[→]** Lucía: the browser and the web app.
> **[→]** Guillem: the orchestrator, the proxy, the video relay and the firewall.
> **[→]** Jorge: the robotics sessions and the training store.
> **[→]** Matteo: the geoinformatics sessions.
> **[→]** And one request crosses all of it, from Ana's click to her desktop.

### 25 · Live demo
> Enough slides. Let's do it live, at simcloud.guillemfustier.com: log in, launch, and drive a robot from a laptop.
